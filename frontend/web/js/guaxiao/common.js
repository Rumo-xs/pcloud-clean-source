/**
 * guaxiao/common.js - 通用工具 + 站点管理 + 批量刮削
 * 拆分自原 guaxiao.js，保持全局函数作用域供 HTML onclick 直接调用
 */
'use strict';

// 共享状态变量（原 IIFE 顶部私有变量，现全局化以供各模块共享）
var currentGuaxiaoMode = '';
var currentVideoId = '';
var currentPosterUrl = '';
// 待手工处理区选中项（vid_id 列表）
var _manualRestoreSelectedIds = new Set();
// 待手工处理区全量数据缓存（来自最近一次列表加载）
var _manualRestoreCache = [];
// 刮削列表全量数据缓存（用于搜索过滤）
var _guaxiaoListCache = [];

// showToast / getCSRFToken / ensureCSRF 已统一由 utils.js 提供，此处不再重复定义。

function cleanVideoName(name) {
    if (!name) return '';
    return name
        .replace(/^[a-zA-Z0-9.-]+\@/, '')
        .replace(/\./g, ' ')
        .replace(/\s+/g, ' ')
        .trim();
}

function cleanVideoNameInput(input) {
    var val = input.value;
    var cleaned = cleanVideoName(val);
    if (cleaned !== val) {
        input.value = cleaned;
    }
}

function guaxiaoApi(url, options) {
    options = options || {};
    options.headers = options.headers || {};
    if (options.qs && typeof options.qs === 'object') {
        var q = Object.keys(options.qs).map(function(k) {
            var v = options.qs[k];
            if (v == null || v === '') return '';
            return encodeURIComponent(k) + '=' + encodeURIComponent(String(v));
        }).filter(Boolean).join('&');
        if (q) url += (url.indexOf('?') >= 0 ? '&' : '?') + q;
    }
    return ensureCSRF().then(function(token) {
        options.headers['X-CSRF-Token'] = token;
        if (options.body && typeof options.body === 'object') {
            options.headers['Content-Type'] = 'application/json';
            options.body = JSON.stringify(options.body);
        }
        return fetch(url, options).then(function(r) {
            if (r.status === 401) {
                location.href = '/login';
                throw new Error('未登录');
            }
            return r.json();
        });
    });
}

function escapeHtml(str) {
    if (!str) return '';
    return str.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

// ===== 联网搜索海报 =====
// 存储最近一次自动刮削的多源数据
var _currentFieldSources = {};

function autoscrapeGuaxiao() {
    if (!currentVideoId) {
        showToast('请先选择视频', 'error');
        return;
    }
    var codeInput = document.getElementById('guaxiao-code');
    var titleInput = document.getElementById('guaxiao-title');
    var keyword = codeInput ? codeInput.value.trim() : '';
    if (!keyword) {
        keyword = titleInput ? titleInput.value.trim() : '';
    }
    if (!keyword) {
        // 原来这里用 prompt 让用户补一个关键词 —— Electron 壳里 prompt 不可用（无弹窗、返回 null），
        // 表现为「点自动刮削毫无反应」。媒体编号/标题本来就在表单里，直接引导去填即可。
        showToast('请先填写「媒体编号」或「视频名」再自动刮削', 'error');
        if (codeInput) codeInput.focus();
        else if (titleInput) titleInput.focus();
        return;
    }

    var hint = document.getElementById('guaxiao-poster-hint');
    if (hint) hint.textContent = '正在联网自动刮削...';

    guaxiaoApi('/api/guaxiao/autoscrape', {
        method: 'POST',
        body: {keyword: keyword}
    }).then(function(r) {
        if (!r.success) {
            if (hint) hint.textContent = '自动刮削失败';
            showToast(r.error || '自动刮削失败', 'error');
            return;
        }

        var data = r.data || {};
        var fieldSources = r.field_sources || {};
        _currentFieldSources = fieldSources;

        if (data.code) {
            var ci = document.getElementById('guaxiao-code');
            if (ci) ci.value = data.code;
        }
        if (data.title) {
            var ti = document.getElementById('guaxiao-title');
            if (ti) ti.value = cleanVideoName(data.title);
        }
        if (data.poster) {
            currentPosterUrl = data.poster;
            var box = document.getElementById('guaxiao-poster-box');
            if (box) {
                box.innerHTML = '<img src="' + data.poster + '" class="guaxiao-poster-img" id="guaxiao-poster-img">';
            }
        }
        if (data.actors) {
            var ai = document.getElementById('guaxiao-actors');
            if (ai) ai.value = data.actors;
        }
        if (data.actor_images && data.actor_images.length > 0) {
            var listEl = document.getElementById('guaxiao-actor-images-list');
            if (listEl) {
                listEl.innerHTML = '';
                data.actor_images.forEach(function(item) {
                    var selectedImage = '';
                    if (item.images && item.images.length > 0) {
                        var idx = parseInt(item.selected) || 0;
                        if (idx >= 0 && idx < item.images.length) {
                            selectedImage = item.images[idx];
                        } else {
                            selectedImage = item.images[0];
                        }
                    }
                    addActorImageRow(item.name || '', selectedImage, item.images || []);
                });
            }
        }
        if (data.tags && data.tags.length > 0) {
            var tagInput = document.getElementById('guaxiao-tags');
            if (tagInput) tagInput.value = data.tags.join(', ');
        }
        if (data.author) {
            var authInput = document.getElementById('guaxiao-author');
            if (authInput) authInput.value = data.author;
        }
        if (data.description) {
            var descInput = document.getElementById('guaxiao-description');
            if (descInput) descInput.value = data.description;
        }
        if (data.duration) {
            var durInput = document.getElementById('guaxiao-duration');
            if (durInput) durInput.value = data.duration;
        }

        // 为每个有多个来源的字段添加源选择下拉菜单
        _renderFieldSourceSelectors(fieldSources);

        var sourceCount = Object.keys(fieldSources).reduce(function(sum, k) {
            return sum + (fieldSources[k].length > 1 ? 1 : 0);
        }, 0);

        if (hint) {
            if (sourceCount > 0) {
                hint.textContent = '自动刮削完成（' + sourceCount + '个字段有多源，可切换）';
            } else {
                hint.textContent = '自动刮削完成（来源: ' + (data.source || '未知') + '）';
            }
        }
        showToast('自动刮削成功，已填充元数据');
    }).catch(function(e) {
        if (hint) hint.textContent = '自动刮削失败';
        showToast(e.message || '自动刮削失败', 'error');
    });
}

function _renderFieldSourceSelectors(fieldSources) {
    // 为有多源的字段渲染源选择下拉菜单
    var fieldMap = {
        'title': {id: 'guaxiao-title', label: '标题'},
        'code': {id: 'guaxiao-code', label: '媒体编号'},
        'poster': {id: 'guaxiao-poster-box', label: '海报', isPoster: true},
        'actors': {id: 'guaxiao-actors', label: '演员', isArray: true},
        'tags': {id: 'guaxiao-tags', label: '标签', isArray: true},
        'description': {id: 'guaxiao-description', label: '简介'},
        'author': {id: 'guaxiao-author', label: '作者'},
        'publisher': {id: 'guaxiao-author', label: '发行商'},
        'director': {id: 'guaxiao-author', label: '导演'},
        'release_date': {id: 'guaxiao-release_date', label: '发行日期'},
        'duration': {id: 'guaxiao-duration', label: '时长'}
    };

    for (var field in fieldSources) {
        var sources = fieldSources[field];
        if (!sources || sources.length <= 1) continue;

        var cfg = fieldMap[field];
        if (!cfg) continue;

        var inputEl = document.getElementById(cfg.id);
        if (!inputEl) continue;

        // 海报字段特殊处理：源选择器插入海报列（hint 之后，actions 之前）
        if (cfg.isPoster) {
            var posterCol = inputEl.closest ? inputEl.closest('.guaxiao-poster-col') : _findParent(inputEl, 'guaxiao-poster-col');
            if (!posterCol) continue;

            var oldPosterSelector = posterCol.querySelector('.field-source-selector');
            if (oldPosterSelector) oldPosterSelector.remove();

            var posterWrap = document.createElement('div');
            posterWrap.className = 'field-source-selector';
            posterWrap.style.cssText = 'margin-top:4px;display:flex;align-items:center;gap:6px;font-size:11px';

            var posterLabel = document.createElement('span');
            posterLabel.style.cssText = 'color:var(--accent);white-space:nowrap';
            posterLabel.textContent = '海报来源';

            var posterSelect = document.createElement('select');
            posterSelect.style.cssText = 'padding:2px 6px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--text);font-size:11px;cursor:pointer;flex:1;min-width:0';

            sources.forEach(function(src, idx) {
                var opt = document.createElement('option');
                opt.value = idx;
                var preview = String(src.value || '');
                if (preview.length > 30) preview = preview.substring(0, 30) + '...';
                opt.textContent = (src.source || '未知') + ': ' + preview;
                posterSelect.appendChild(opt);
            });

            posterSelect.onchange = function() {
                var idx = parseInt(this.value);
                var srcs = _currentFieldSources['poster'];
                if (!srcs || idx < 0 || idx >= srcs.length) return;
                var val = srcs[idx].value;
                currentPosterUrl = val;
                var box = document.getElementById('guaxiao-poster-box');
                if (box && val) {
                    box.innerHTML = '<img src="' + val + '" class="guaxiao-poster-img" id="guaxiao-poster-img">';
                }
            };

            posterWrap.appendChild(posterLabel);
            posterWrap.appendChild(posterSelect);

            var hintEl = document.getElementById('guaxiao-poster-hint');
            if (hintEl && hintEl.nextSibling) {
                posterCol.insertBefore(posterWrap, hintEl.nextSibling);
            } else {
                posterCol.appendChild(posterWrap);
            }
            continue;
        }

        // 其他字段：找到输入框所在的 setting-control 容器
        var container = inputEl.closest ? inputEl.closest('.setting-control') : _findParent(inputEl, 'setting-control');
        if (!container) continue;

        // 移除旧的源选择器
        var oldSelector = container.querySelector('.field-source-selector');
        if (oldSelector) oldSelector.remove();

        // 创建源选择下拉菜单
        var selectWrap = document.createElement('div');
        selectWrap.className = 'field-source-selector';
        selectWrap.style.cssText = 'margin-top:4px;display:flex;align-items:center;gap:6px;font-size:11px';

        var label = document.createElement('span');
        label.style.cssText = 'color:var(--accent);white-space:nowrap';
        label.textContent = '来源';

        var select = document.createElement('select');
        select.style.cssText = 'padding:2px 6px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--text);font-size:11px;cursor:pointer;flex:1;min-width:0';

        sources.forEach(function(src, idx) {
            var opt = document.createElement('option');
            opt.value = idx;
            var preview = '';
            if (Array.isArray(src.value)) {
                preview = src.value.join(', ');
            } else {
                preview = String(src.value || '');
            }
            if (preview.length > 30) preview = preview.substring(0, 30) + '...';
            opt.textContent = (src.source || '未知') + ': ' + preview;
            select.appendChild(opt);
        });

        // 选择变更时更新字段值
        select.onchange = (function(fieldKey, inputId, isArray) {
            return function() {
                var idx = parseInt(this.value);
                var sources = _currentFieldSources[fieldKey];
                if (!sources || idx < 0 || idx >= sources.length) return;
                var val = sources[idx].value;

                if (isArray) {
                    var input = document.getElementById(inputId);
                    if (input && Array.isArray(val)) {
                        input.value = val.join(', ');
                    }
                } else {
                    var input = document.getElementById(inputId);
                    if (input) input.value = String(val || '');
                }
            };
        })(field, cfg.id, cfg.isArray || false);

        selectWrap.appendChild(label);
        selectWrap.appendChild(select);
        container.appendChild(selectWrap);
    }
}

function _findParent(el, className) {
    while (el && el.parentElement) {
        el = el.parentElement;
        if (el.classList && el.classList.contains(className)) return el;
    }
    return null;
}

// ===== 配置区：网站启用选项 =====
var _guaxiaoAllSites = [];
var _guaxiaoEnabledSites = [];

function loadGuaxiaoSites() {
    var list = document.getElementById('guaxiao-sites-list');
    if (!list) return;
    list.innerHTML = '<div style="padding:8px;color:var(--text3);font-size:12px">加载中...</div>';

    guaxiaoApi('/api/guaxiao/sites').then(function(r) {
        if (!r.success) return;
        _guaxiaoAllSites = r.all_sites || [];
        _guaxiaoEnabledSites = r.sites || [];
        _guaxiaoCustomSites = r.custom_sites || [];
        renderGuaxiaoSites();
        renderCustomSitesList();
    }).catch(function(e) {
        list.innerHTML = '<div style="padding:8px;color:#e5535b;font-size:12px">加载失败: ' + escapeHtml(e.message) + '</div>';
    });
}

function renderGuaxiaoSites() {
    var list = document.getElementById('guaxiao-sites-list');
    if (!list) return;
    list.innerHTML = '';
    // 内置站点已清空（2026-10-25），只剩用户自己加的自定义站点；
    // 两者都为空时才给一行提示，避免整块区域空着。
    if (_guaxiaoAllSites.length === 0 && (_guaxiaoCustomSites || []).length === 0) {
        list.innerHTML = '<div style="padding:8px;color:var(--text3);font-size:12px">暂无网站</div>';
        return;
    }
    _guaxiaoAllSites.forEach(function(site) {
        var row = document.createElement('div');
        row.className = 'guaxiao-site-row';
        var enabled = _guaxiaoEnabledSites.indexOf(site.key) !== -1;
        row.innerHTML =
            '<input type="checkbox" id="site-cb-' + site.key + '" ' + (enabled ? 'checked' : '') + ' onchange="toggleGuaxiaoSite(\'' + site.key + '\')">' +
            '<span class="site-name">' + escapeHtml(site.name) + '</span>' +
            '<span class="site-desc">' + escapeHtml(site.desc) + '</span>';
        list.appendChild(row);
    });

    // 追加自定义网站到启用列表
    (_guaxiaoCustomSites || []).forEach(function(site) {
        var row = document.createElement('div');
        row.className = 'guaxiao-site-row';
        var enabled = _guaxiaoEnabledSites.indexOf(site.id) !== -1;
        row.innerHTML =
            '<input type="checkbox" id="site-cb-' + site.id + '" ' + (enabled ? 'checked' : '') + ' onchange="toggleGuaxiaoSite(\'' + site.id + '\')">' +
            '<span class="site-name"><img src="/icons/ic_globe.svg" alt="" class="icon-sm"> ' + escapeHtml(site.name) + '</span>' +
            '<span class="site-desc">' + escapeHtml(site.url_template || '') + '</span>';
        list.appendChild(row);
    });
}

function toggleGuaxiaoSite(key) {
    var cb = document.getElementById('site-cb-' + key);
    if (!cb) return;
    var idx = _guaxiaoEnabledSites.indexOf(key);
    if (cb.checked && idx === -1) {
        _guaxiaoEnabledSites.push(key);
    } else if (!cb.checked && idx !== -1) {
        _guaxiaoEnabledSites.splice(idx, 1);
    }
}

function saveGuaxiaoSites() {
    guaxiaoApi('/api/guaxiao/sites', {
        method: 'POST',
        body: {sites: _guaxiaoEnabledSites}
    }).then(function(r) {
        if (r.success) {
            _guaxiaoEnabledSites = r.sites || [];
            showToast('配置已保存');
        } else {
            showToast(r.error || '保存失败', 'error');
        }
    }).catch(function(e) { showToast(e.message, 'error'); });
}

// ===== 自定义解析网站管理 =====
var _guaxiaoCustomSites = [];

function renderCustomSitesList() {
    var list = document.getElementById('custom-sites-list');
    if (!list) return;
    list.innerHTML = '';
    if (!_guaxiaoCustomSites || _guaxiaoCustomSites.length === 0) {
        list.innerHTML = '<div style="padding:12px;text-align:center;color:var(--text3);font-size:12px">暂无自定义网站，点击右上角"添加网站"创建</div>';
        return;
    }
    _guaxiaoCustomSites.forEach(function(site) {
        var row = document.createElement('div');
        row.style.cssText = 'padding:10px 12px;border:1px solid var(--border);border-radius:6px;margin-bottom:8px;background:var(--glass)';
        var ruleCount = Object.keys(site.rules || {}).length;
        var enabled = _guaxiaoEnabledSites.indexOf(site.id) !== -1;
        row.innerHTML =
            '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">' +
                '<div style="display:flex;align-items:center;gap:8px">' +
                    '<span style="font-weight:600;color:var(--text);font-size:13px"><img src="/icons/ic_globe.svg" alt="" class="icon-sm"> ' + escapeHtml(site.name) + '</span>' +
                    (enabled ? '<span style="font-size:10px;padding:2px 6px;background:#43e97b22;color:#43e97b;border-radius:3px">已启用</span>' : '<span style="font-size:10px;padding:2px 6px;background:var(--glass-hover);color:var(--text3);border-radius:3px">未启用</span>') +
                '</div>' +
                '<div style="display:flex;gap:4px">' +
                    '<button class="btn btn-sm btn-ghost" onclick="openCustomSiteEditor(\'' + site.id + '\')"><img src="/icons/ic_edit.svg" alt="" class="icon-sm"> 编辑</button>' +
                    '<button class="btn btn-sm btn-danger" onclick="deleteCustomSite(\'' + site.id + '\')"><img src="/icons/ic_delete.svg" alt="" class="icon-sm"> 删除</button>' +
                '</div>' +
            '</div>' +
            '<div style="font-size:11px;color:var(--text3);word-break:break-all;margin-bottom:4px">URL: ' + escapeHtml(site.url_template || '') + '</div>' +
            '<div style="font-size:11px;color:var(--text3)">已配置 ' + ruleCount + ' 条解析规则</div>';
        list.appendChild(row);
    });
}

function openCustomSiteEditor(siteId) {
    var modal = document.getElementById('custom-site-modal');
    if (!modal) return;
    var titleEl = document.getElementById('custom-site-modal-title');

    // 清空表单
    document.getElementById('custom-site-id').value = '';
    document.getElementById('custom-site-name').value = '';
    document.getElementById('custom-site-url').value = '';
    document.getElementById('custom-site-verify-ssl').checked = true;
    document.getElementById('custom-site-timeout').value = 12;
    document.getElementById('custom-site-search-url').value = '';
    document.querySelectorAll('.rule-input').forEach(function(input) { input.value = ''; });
    document.querySelectorAll('.rule-result').forEach(function(el) {
        el.innerHTML = '—';
        el.style.borderColor = 'var(--border)';
    });
    var resultEl = document.getElementById('custom-site-test-result');
    if (resultEl) { resultEl.style.display = 'none'; resultEl.innerHTML = ''; }
    document.getElementById('custom-site-test-keyword').value = '';

    if (siteId) {
        // 编辑模式
        titleEl.innerHTML = '<img src="/icons/ic_globe.svg" alt="" class="icon-sm"> 编辑自定义解析网站';
        var site = (_guaxiaoCustomSites || []).find(function(s) { return s.id === siteId; });
        if (site) {
            document.getElementById('custom-site-id').value = site.id || '';
            document.getElementById('custom-site-name').value = site.name || '';
            document.getElementById('custom-site-url').value = site.url_template || '';
            document.getElementById('custom-site-verify-ssl').checked = site.verify_ssl !== false;
            document.getElementById('custom-site-timeout').value = site.timeout || 12;

            // 搜索规则
            var sr = site.search_rules || {};
            document.getElementById('custom-site-search-url').value = sr.result_url || '';

            // 详情页规则（兼容旧配置的 rules）
            var dr = site.detail_rules || site.rules || {};
            document.querySelectorAll('.rule-input').forEach(function(input) {
                var field = input.getAttribute('data-field');
                input.value = dr[field] || '';
            });
        }
    } else {
        titleEl.innerHTML = '<img src="/icons/ic_globe.svg" alt="" class="icon-sm"> 添加自定义解析网站';
    }

    modal.style.display = 'flex';
}

function closeCustomSiteEditor(e) {
    if (e && e.target !== e.currentTarget) return;
    var modal = document.getElementById('custom-site-modal');
    if (modal) modal.style.display = 'none';
}

function collectCustomSiteConfig() {
    var detail_rules = {};
    document.querySelectorAll('.rule-input').forEach(function(input) {
        var field = input.getAttribute('data-field');
        var v = input.value.trim();
        if (v) detail_rules[field] = v;
    });

    var search_rules = {};
    var searchUrlRule = document.getElementById('custom-site-search-url').value.trim();
    if (searchUrlRule) {
        search_rules['result_url'] = searchUrlRule;
    }

    return {
        id: document.getElementById('custom-site-id').value.trim(),
        name: document.getElementById('custom-site-name').value.trim(),
        url_template: document.getElementById('custom-site-url').value.trim(),
        verify_ssl: document.getElementById('custom-site-verify-ssl').checked,
        timeout: parseInt(document.getElementById('custom-site-timeout').value) || 12,
        detail_rules: detail_rules,
        search_rules: search_rules
    };
}

function saveCustomSite() {
    var cfg = collectCustomSiteConfig();
    if (!cfg.name) { showToast('请输入网站名称', 'error'); return; }
    if (!cfg.url_template) { showToast('请输入URL模板', 'error'); return; }
    if (cfg.url_template.indexOf('{keyword}') === -1) {
        showToast('URL模板必须包含 {keyword} 占位符', 'error'); return;
    }

    guaxiaoApi('/api/guaxiao/custom_sites', {
        method: 'POST',
        body: cfg
    }).then(function(r) {
        if (r.success) {
            showToast('保存成功');
            closeCustomSiteEditor();
            loadGuaxiaoSites();
        } else {
            showToast(r.error || '保存失败', 'error');
        }
    }).catch(function(e) { showToast(e.message || '保存失败', 'error'); });
}

function deleteCustomSite(siteId) {
    if (!confirm('确定删除该自定义网站配置吗？')) return;
    guaxiaoApi('/api/guaxiao/custom_sites/' + encodeURIComponent(siteId), {
        method: 'POST'
    }).then(function(r) {
        if (r.success) {
            showToast('删除成功');
            loadGuaxiaoSites();
        } else {
            showToast(r.error || '删除失败', 'error');
        }
    }).catch(function(e) { showToast(e.message || '删除失败', 'error'); });
}

function testCustomSite() {
    var keyword = document.getElementById('custom-site-test-keyword').value.trim();
    if (!keyword) { showToast('请输入测试关键词', 'error'); return; }

    var cfg = collectCustomSiteConfig();
    if (!cfg.url_template) { showToast('请先填写URL模板', 'error'); return; }

    // 重置所有结果显示为"加载中"
    document.querySelectorAll('.rule-result').forEach(function(el) {
        var field = el.getAttribute('data-result');
        var inputEl = document.querySelector('.rule-input[data-field="' + field + '"]');
        if (inputEl && inputEl.value.trim()) {
            el.innerHTML = '<span style="color:var(--text3)"><img src="/icons/ic_refresh.svg" alt="" class="icon-sm"> 解析中...</span>';
            el.style.borderColor = 'var(--border)';
        } else {
            el.innerHTML = '<span style="color:var(--text3)">未配置规则</span>';
        }
    });

    var resultEl = document.getElementById('custom-site-test-result');
    resultEl.style.display = 'block';
    resultEl.innerHTML = '<div style="color:var(--text3)"><img src="/icons/ic_refresh.svg" alt="" class="icon-sm"> 正在请求并解析...</div>';

    guaxiaoApi('/api/guaxiao/custom_sites/test', {
        method: 'POST',
        body: Object.assign({}, cfg, {keyword: keyword})
    }).then(function(r) {
        if (!r.success) {
            resultEl.innerHTML = '<div style="color:#e5535b"><img src="/icons/ic_error.svg" alt="" class="icon-sm"> ' + escapeHtml(r.error || '测试失败') + '</div>';
            // 所有有规则的字段标记为失败
            document.querySelectorAll('.rule-result').forEach(function(el) {
                var field = el.getAttribute('data-result');
                var inputEl = document.querySelector('.rule-input[data-field="' + field + '"]');
                if (inputEl && inputEl.value.trim()) {
                    el.innerHTML = '<span style="color:#e5535b"><img src="/icons/ic_error.svg" alt="" class="icon-sm"> 失败</span>';
                    el.style.borderColor = '#e5535b';
                }
            });
            return;
        }
        var results = r.results || [];
        if (results.length === 0) {
            resultEl.innerHTML = '<div style="color:var(--text3)"><img src="/icons/ic_warning.svg" alt="" class="icon-sm"> 未解析到任何数据，请检查规则或网络</div>';
            document.querySelectorAll('.rule-result').forEach(function(el) {
                var field = el.getAttribute('data-result');
                var inputEl = document.querySelector('.rule-input[data-field="' + field + '"]');
                if (inputEl && inputEl.value.trim()) {
                    el.innerHTML = '<span style="color:#e5535b">无数据</span>';
                    el.style.borderColor = '#e5535b';
                }
            });
            return;
        }

        var data = results[0];

        // 分发各字段结果到右侧显示区
        function setFieldResult(field, value, isMulti) {
            var el = document.querySelector('.rule-result[data-result="' + field + '"]');
            if (!el) return;
            var inputEl = document.querySelector('.rule-input[data-field="' + field + '"]');
            if (!inputEl || !inputEl.value.trim()) return; // 未配置规则的字段不更新

            if (value === null || value === undefined || value === '' ||
                (Array.isArray(value) && value.length === 0)) {
                el.innerHTML = '<span style="color:#e5535b"><img src="/icons/ic_error.svg" alt="" class="icon-sm"> 未匹配</span>';
                el.style.borderColor = '#e5535b';
                return;
            }

            var display;
            if (Array.isArray(value)) {
                display = value.join(' / ');
            } else {
                display = String(value);
            }
            if (display.length > 150) display = display.substring(0, 150) + '...';

            el.innerHTML = '<span style="color:#43e97b"><img src="/icons/ic_check.svg" alt="" class="icon-sm"> </span><span style="color:var(--text2)">' + escapeHtml(display) + '</span>';
            el.style.borderColor = '#43e97b';
        }

        setFieldResult('title', data.title);
        setFieldResult('code', data.code);
        setFieldResult('poster', data.poster);
        setFieldResult('actors', data.actors, true);
        setFieldResult('tags', data.tags, true);
        setFieldResult('description', data.description);
        setFieldResult('director', data.director);
        setFieldResult('publisher', data.publisher);
        setFieldResult('release_date', data.release_date);

        // 底部汇总：显示请求URL和海报预览
        var html = '<div style="color:var(--text);font-weight:600;margin-bottom:6px"><img src="/icons/ic_success.svg" alt="" class="icon-sm"> 解析完成</div>';
        html += '<div style="color:var(--text3);font-size:11px;margin-bottom:6px;word-break:break-all">请求URL: ' + escapeHtml(r.request_url || '') + '</div>';
        if (data.poster) {
            html += '<div style="margin-top:8px"><img src="' + escapeHtml(data.poster) + '" style="max-width:120px;max-height:160px;border-radius:4px;border:1px solid var(--border)" onerror="this.style.display=\'none\'"></div>';
        }
        resultEl.innerHTML = html;
    }).catch(function(e) {
        resultEl.innerHTML = '<div style="color:#e5535b"><img src="/icons/ic_error.svg" alt="" class="icon-sm"> ' + escapeHtml(e.message || '测试失败') + '</div>';
        document.querySelectorAll('.rule-result').forEach(function(el) {
            var field = el.getAttribute('data-result');
            var inputEl = document.querySelector('.rule-input[data-field="' + field + '"]');
            if (inputEl && inputEl.value.trim()) {
                el.innerHTML = '<span style="color:#e5535b"><img src="/icons/ic_error.svg" alt="" class="icon-sm"> 错误</span>';
                el.style.borderColor = '#e5535b';
            }
        });
    });
}

function showBatchScrapeModal() {
    document.getElementById('batch-scrape-modal').style.display = 'flex';
    document.getElementById('batch-scrape-status').textContent = '';
    document.getElementById('batch-scrape-results').style.display = 'none';
    document.getElementById('batch-scrape-results').innerHTML = '';
    toggleSmartScrapeUI();
}

function exportGuaxiaoMetadata() {
    if (!confirm('确定将当前刮削数据导出到 video_Metadata 目录做备份吗？\n\n'
                 + '· 每个视频生成 {文件名}_metadata.json\n'
                 + '· 根目录生成 video_list.json（每项格式：视频文件名,视频文件名）')) {
        return;
    }
    showToast('正在导出...', 'info');
    guaxiaoApi('/api/guaxiao/export_metadata', {method: 'POST'}).then(function(r) {
        if (r.success) {
            showToast(r.message || ('已导出 ' + r.exported + ' 个视频元数据'));
        } else {
            showToast(r.error || '导出失败', 'error');
        }
    }).catch(function(e) {
        showToast(e.message || '导出失败', 'error');
    });
}

function closeBatchScrapeModal(e) {
    if (e && e.target !== e.currentTarget) return;
    document.getElementById('batch-scrape-modal').style.display = 'none';
}

function toggleSmartScrapeUI() {
    var smartEl = document.getElementById('batch-smart-scrape');
    var on = !!(smartEl && smartEl.checked);
    ['batch-scrape-tasks', 'batch-online-match', 'batch-translate-non-chinese'].forEach(function(id) {
        var el = document.getElementById(id);
        if (el) el.disabled = on;
    });
    var hint = document.getElementById('batch-smart-hint');
    if (hint) hint.style.display = on ? 'block' : 'none';
}

function updateBatchProgress(done, total) {
    var progressWrap = document.getElementById('batch-progress-wrap');
    var progressBar = document.getElementById('batch-progress-bar');
    var progressText = document.getElementById('batch-progress-text');
    if (progressWrap) progressWrap.style.display = 'flex';
    if (progressBar) progressBar.style.width = (total > 0 ? (done / total * 100) : 0) + '%';
    if (progressText) progressText.textContent = done + '/' + total;
}

function sumBatchResults(arr, success) {
    return arr.filter(function(r) { return success ? r.success : r.manual; }).length;
}

function renderBatchResults(allResults, statusEl, resultsEl, doneLabel) {
    resultsEl.style.display = 'block';
    var successCount = sumBatchResults(allResults, true);
    var manualCount = sumBatchResults(allResults, false);
    var html = '<div style="font-size:12px;color:var(--text3);margin-bottom:8px">' + doneLabel + '：成功 ' + successCount + ' 个，待手工 ' + manualCount + ' 个</div>';
    allResults.forEach(function(item) {
        var color = item.success ? '#4ade80' : '#fbbf24';
        var icon = item.success ? '<img src="/icons/ic_check.svg" alt="" class="icon-sm">' : '<img src="/icons/ic_warning.svg" alt="" class="icon-sm">';
        html += '<div style="padding:6px;border-bottom:1px solid var(--border);font-size:12px;display:flex;justify-content:space-between;align-items:center">';
        html += '<span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--text)">' + escapeHtml(item.name) + '</span>';
        html += '<span style="margin-left:8px;color:' + color + '">' + icon + ' ' + escapeHtml(item.message) + '</span>';
        html += '</div>';
    });
    resultsEl.innerHTML = html;
    statusEl.textContent = doneLabel;
    var progressWrap = document.getElementById('batch-progress-wrap');
    if (progressWrap) {
        setTimeout(function() { progressWrap.style.display = 'none'; }, 3000);
    }
}

function startSmartBatchScrape() {
    var statusEl = document.getElementById('batch-scrape-status');
    var resultsEl = document.getElementById('batch-scrape-results');

    statusEl.textContent = '正在获取未刮削视频列表...';
    resultsEl.style.display = 'none';
    resultsEl.innerHTML = '';

    guaxiaoApi('/api/guaxiao/unscraped').then(function(r) {
        if (!r.success || !r.videos || r.videos.length === 0) {
            statusEl.textContent = r.error || '没有未刮削的视频';
            return;
        }

        var total = r.videos.length;
        var completed = 0;
        var allResults = [];

        updateBatchProgress(0, total);
        statusEl.textContent = '智能刮削中（AI 解析文件名，每批 20 个）...';

        function step() {
            guaxiaoApi('/api/guaxiao/batch_scrape', {
                method: 'POST',
                body: { smart_scrape: true, limit: 20 }
            }).then(function(res) {
                if (!res.success) {
                    statusEl.textContent = res.error || '智能刮削失败';
                    var pw = document.getElementById('batch-progress-wrap');
                    if (pw) pw.style.display = 'none';
                    return;
                }
                allResults = allResults.concat(res.results || []);
                completed += (res.results || []).length;
                updateBatchProgress(completed, total);
                var okCount = (res.results || []).filter(function(x) { return x.success; }).length;
                if (res.remaining > 0 && okCount === 0) {
                    // 本批全部失败（多为 AI 请求异常，未写入）：停止循环，已成功项不受影响
                    renderBatchResults(allResults, statusEl, resultsEl, '智能刮削已停止（本批全部失败）');
                    statusEl.textContent = 'AI 请求连续失败，已停止；剩余视频仍保留未刮削，可稍后重试';
                    return;
                }
                if (res.remaining > 0 && (res.results || []).length > 0) {
                    step();
                } else {
                    renderBatchResults(allResults, statusEl, resultsEl, '智能刮削完成');
                }
            }).catch(function(e) {
                statusEl.textContent = '智能刮削失败: ' + (e.message || '网络错误');
            });
        }

        step();
    }).catch(function(e) {
        statusEl.textContent = '批量刮削失败: ' + e.message;
    });
}

function startBatchScrape() {
    var smartEl = document.getElementById('batch-smart-scrape');
    if (smartEl && smartEl.checked) {
        return startSmartBatchScrape();
    }

    var maxTasks = parseInt(document.getElementById('batch-scrape-tasks').value) || 3;
    var onlineMatch = document.getElementById('batch-online-match').checked;
    var translateNonChinese = document.getElementById('batch-translate-non-chinese').checked;

    var statusEl = document.getElementById('batch-scrape-status');
    var resultsEl = document.getElementById('batch-scrape-results');

    statusEl.textContent = '正在获取未刮削视频列表...';
    resultsEl.style.display = 'none';
    resultsEl.innerHTML = '';

    guaxiaoApi('/api/guaxiao/unscraped').then(function(r) {
        if (!r.success || !r.videos || r.videos.length === 0) {
            statusEl.textContent = r.error || '没有未刮削的视频';
            return;
        }

        var allTasks = r.videos;
        var total = allTasks.length;
        var completed = 0;
        var allResults = [];
        var running = 0;
        var taskIdx = 0;

        updateBatchProgress(0, total);

        statusEl.textContent = '正在批量刮削中...';

        function runNext() {
            while (running < maxTasks && taskIdx < total) {
                (function(task) {
                    taskIdx++;
                    running++;

                    guaxiaoApi('/api/guaxiao/batch_scrape', {
                        method: 'POST',
                        body: {
                            max_tasks: 1,
                            online_match: onlineMatch,
                            translate_non_chinese: translateNonChinese,
                            vid_id: task.id
                        }
                    }).then(function(res) {
                        if (res.success && res.results) {
                            allResults = allResults.concat(res.results);
                        } else {
                            allResults.push({
                                id: task.id,
                                name: task.name,
                                success: false,
                                manual: true,
                                message: res.error || '刮削失败'
                            });
                        }
                    }).catch(function(e) {
                        allResults.push({
                            id: task.id,
                            name: task.name,
                            success: false,
                            manual: true,
                            message: e.message || '网络错误'
                        });
                    }).then(function() {
                        running--;
                        completed++;
                        updateBatchProgress(completed, total);

                        if (completed >= total) {
                            renderBatchResults(allResults, statusEl, resultsEl, '批量刮削完成');
                        } else {
                            runNext();
                        }
                    });
                })(allTasks[taskIdx]);
            }
        }

        runNext();
    }).catch(function(e) {
        statusEl.textContent = '批量刮削失败: ' + e.message;
    });
}
