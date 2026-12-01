/**
 * ai_settings — AI 管理设置（提示词预设管理 + 翻译 API 配置 + 校对优化选项）
 *
 * ⚠️ 本文件是 `frontend/web/js/ai_settings.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/ai_settings.js`，文件名/路径不变。
 *    改 .ts → 跑 frontend_src\build_ts.bat → 手动重启服务。
 *    逻辑与原 .js 100% 等价，仅做最小类型标注（注解在 emit 阶段剥离，故产物 token 级等价）。
 *
 * 模块形态：**非 IIFE**——大量顶层 `var` / `function`（共享 script 作用域下的全局标识符），
 * 并在文件末尾以 `window.X = X` 显式挂载供 HTML 内联事件调用。不引入 import/export。
 *
 * 依赖（跨文件全局，由 globals.d.ts 登记）：
 *   - `showToast(msg, type)`（utils.ts 出口）
 *   - `confirm(...)`（window 原生）
 * 本文件出口（已登记 globals.d.ts 的 `Window` 侧）：见文件末尾 `window.X = X` 清单。
 */

// ===== AI 供应商 / 配置 / 提示词 内存状态 =====
/** 供应商列表（/api/ai/providers 返回）。 */
var aiProviders: any[] = [];
/** 当前 AI 配置（enabled/provider/configs）。 */
var aiConfig: any = { enabled: false, provider: 'deepseek', configs: {} };
/** 提示词分类列表（/api/ai/prompts 返回）。 */
var aiPromptCategories: any[] = [];
/** 提示词预设列表。 */
var aiPrompts: any[] = [];
/** 各分类的默认预设名映射（category.key → preset.name）。 */
var aiDefaultsByCat: any = {};
/** 全局默认预设名。 */
var aiGlobalDefault: string = '';
/** 是否已初始化（防重复 bootstrap）。 */
var aiInitialized: boolean = false;

/** AI 接口用的 CSRF token（惰性拉取一次后缓存）。 */
var aiCsrfToken: string = '';

/**
 * 统一 AI 接口请求（自动补 Content-Type / JSON 序列化 / CSRF 头）。
 * @param url 请求地址
 * @param opts fetch 选项；body 为对象时自动 JSON.stringify
 * @returns 解析后的 JSON（Promise）
 */
function aiApi(url: string, opts?: any): Promise<any> {
    opts = opts || {};
    opts.headers = opts.headers || {};
    opts.headers['Content-Type'] = 'application/json';
    if (opts.body && typeof opts.body === 'object') {
        opts.body = JSON.stringify(opts.body);
    }
    var doFetch = function(): Promise<any> {
        if (aiCsrfToken) opts.headers['X-CSRF-Token'] = aiCsrfToken;
        return fetch(url, opts).then(function(r: Response): any { return r.json(); });
    };
    if (!aiCsrfToken) {
        return fetch('/api/auth/csrf_token').then(function(r: Response): any { return r.json(); }).then(function(d: any): Promise<any> {
            aiCsrfToken = d.csrf_token || '';
            return doFetch();
        });
    }
    return doFetch();
}

/** 初始化 AI 设置页（幂等：仅首次生效，并行拉取供应商/配置/提示词/校对选项）。 */
function initAiSettings(): void {
    if (aiInitialized) return;
    aiInitialized = true;
    loadAiProviders();
    loadAiConfig();
    loadAiPrompts();
    loadAiProofOptions();
}

/** 拉取 AI 供应商列表并渲染下拉框。 */
function loadAiProviders(): void {
    fetch('/api/ai/providers')
        .then(function(r: Response): any { return r.json(); })
        .then(function(data: any): void {
            if (!data.success) return;
            aiProviders = data.providers || [];
            renderAiProviderSelect();
        });
}

/** 拉取当前 AI 配置并渲染。 */
function loadAiConfig(): void {
    fetch('/api/ai/config')
        .then(function(r: Response): any { return r.json(); })
        .then(function(cfg: any): void {
            if (!cfg.success) return;
            aiConfig = cfg;
            renderAiConfig();
        });
}

/** 渲染供应商下拉框（并回填当前选中项）。 */
function renderAiProviderSelect(): void {
    var sel = document.getElementById('ai-provider-select') as HTMLSelectElement | null;
    if (!sel) return;
    sel.innerHTML = '';
    aiProviders.forEach(function(p: any): void {
        var opt = document.createElement('option');
        opt.value = p.key;
        opt.textContent = p.name + ' - ' + p.desc;
        sel!.appendChild(opt);
    });
    if (aiConfig.provider) sel.value = aiConfig.provider;
    renderAiConfig();
}

/** 渲染 AI 配置区（开关 + 供应商 + 免费额度 + 配置项列表）。 */
function renderAiConfig(): void {
    var sw = document.getElementById('sw-ai_translate_enabled');
    if (sw) sw.classList.toggle('active', !!aiConfig.enabled);

    var sel = document.getElementById('ai-provider-select') as HTMLSelectElement | null;
    if (sel && aiConfig.provider) sel.value = aiConfig.provider;

    var descEl = document.getElementById('ai-provider-desc');
    var curProvider = aiProviders.find(function(p: any): boolean { return p.key === aiConfig.provider; });
    if (descEl && curProvider) {
        descEl.textContent = '免费额度: ' + (curProvider.free_quota || '-');
    }

    var listEl = document.getElementById('ai-config-list');
    if (!listEl) return;
    var configs = aiConfig.configs[aiConfig.provider] || [];
    var html = '';
    for (var j = 0; j < configs.length; j++) {
        html += renderAiConfigItem(j, configs[j], curProvider);
    }
    if (configs.length === 0) {
        html = '<div style="text-align:center;padding:16px;color:var(--text3);font-size:12px">暂无配置，点击下方"添加配置"开始</div>';
    }
    listEl.innerHTML = html;
}

/**
 * 渲染单条配置卡片（按供应商 auth_fields 生成输入框）。
 * @param idx 配置下标
 * @param cfg 配置对象
 * @param providerInfo 供应商元信息（含 auth_fields）
 */
function renderAiConfigItem(idx: number, cfg: any, providerInfo: any): string {
    var html = '<div style="border:1px solid var(--border);border-radius:6px;padding:12px;margin-bottom:8px;background:var(--glass)">';
    html += '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">';
    html += '<span style="font-size:12px;font-weight:600">配置 #' + (idx + 1) + '</span>';
    html += '<button class="btn btn-sm btn-ghost" onclick="deleteAiConfig(' + idx + ')" style="color:var(--danger)"><img src="/icons/ic_delete.svg" alt="" class="icon-sm"> 删除</button>';
    html += '</div>';
    if (providerInfo) {
        for (var i = 0; i < providerInfo.auth_fields.length; i++) {
            var f = providerInfo.auth_fields[i];
            var val = cfg[f.key] || f.default || '';
            html += '<label style="display:block;margin-bottom:4px;font-size:12px;color:var(--text2)">' + escAi(f.label) + (f.required ? ' *' : '') + '</label>';
            html += '<input type="' + (f.type || 'text') + '" value="' + escAi(val) + '" data-idx="' + idx + '" data-field="' + escAi(f.key) + '" oninput="onAiFieldChange(this)" style="width:100%;padding:6px 8px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--text);font-size:13px;margin-bottom:8px">';
        }
    }
    html += '</div>';
    return html;
}

/** 输入框变更时写回内存配置（按 data-idx / data-field 定位）。 */
function onAiFieldChange(input: HTMLInputElement): void {
    var idx = parseInt(input.dataset.idx as string);
    var field = input.dataset.field as string;
    if (!aiConfig.configs[aiConfig.provider]) aiConfig.configs[aiConfig.provider] = [];
    if (!aiConfig.configs[aiConfig.provider][idx]) aiConfig.configs[aiConfig.provider][idx] = {};
    aiConfig.configs[aiConfig.provider][idx][field] = input.value;
}

/** 供应商下拉变更 → 更新内存并重渲染。 */
function onAiProviderChange(): void {
    var sel = document.getElementById('ai-provider-select') as HTMLSelectElement | null;
    aiConfig.provider = sel!.value;
    renderAiConfig();
}

/** 切换「AI 翻译」总开关并立即保存。 */
function toggleAiTranslateEnabled(): void {
    aiConfig.enabled = !aiConfig.enabled;
    renderAiConfig();
    saveAiConfig(true);
}

/** 追加一条空配置（按当前供应商）。 */
function addAiConfig(): void {
    if (!aiConfig.configs[aiConfig.provider]) aiConfig.configs[aiConfig.provider] = [];
    aiConfig.configs[aiConfig.provider].push({});
    renderAiConfig();
}

/** 删除指定下标配置（需确认）。 */
function deleteAiConfig(idx: number): void {
    if (!confirm('确定删除配置 #' + (idx + 1) + '？')) return;
    aiConfig.configs[aiConfig.provider].splice(idx, 1);
    renderAiConfig();
}

/**
 * 保存 AI 配置到后端。
 * @param silent 为真时不弹成功提示（用于开关自动保存）
 */
function saveAiConfig(silent?: boolean): void {
    aiApi('/api/ai/config', {method: 'POST', body: {
        enabled: aiConfig.enabled,
        provider: aiConfig.provider,
        configs: aiConfig.configs
    }}).then(function(r: any): void {
        if (!silent) showToast(r.success ? 'API配置已保存' : '保存失败: ' + (r.error || ''), r.success ? 'success' : 'error');
    });
}

/** 测试当前供应商首条配置的连通性。 */
function testAiConnection(): void {
    var configs = aiConfig.configs[aiConfig.provider] || [];
    if (configs.length === 0) { showToast('请先添加配置', 'error'); return; }
    showToast('正在测试连接...', 'info');
    aiApi('/api/ai/test', {method: 'POST', body: {
        provider: aiConfig.provider,
        config: configs[0]
    }}).then(function(r: any): void {
        showToast(r.message, r.success ? 'success' : 'error');
    });
}

// ===== 提示词预设管理 =====

/** 拉取提示词预设 / 分类 / 各类默认值并渲染。 */
function loadAiPrompts(): void {
    fetch('/api/ai/prompts')
        .then(function(r: Response): any { return r.json(); })
        .then(function(data: any): void {
            if (!data.success) return;
            aiPrompts = data.prompts || [];
            aiPromptCategories = data.categories || [];
            aiDefaultsByCat = data.defaults_by_category || {};
            aiGlobalDefault = data.global_default || '';
            renderAiPrompts();
            renderCategoryDefaults();
        });
}

/** 渲染提示词预设列表（含编辑/设默认/删除按钮）。 */
function renderAiPrompts(): void {
    var listEl = document.getElementById('ai-prompt-list');
    if (!listEl) return;
    if (aiPrompts.length === 0) {
        listEl.innerHTML = '<div style="text-align:center;padding:16px;color:var(--text3);font-size:12px">暂无预设，点击上方"新建预设"创建</div>';
        return;
    }
    var html = '';
    aiPrompts.forEach(function(p: any): void {
        var isGlobal = aiGlobalDefault === p.name;
        var cat = aiPromptCategories.find(function(c: any): boolean { return c.key === p.category; });
        var catName = cat ? cat.name : p.category;
        html += '<div style="border:1px solid var(--border);border-radius:6px;padding:12px;margin-bottom:8px;background:var(--glass)">';
        html += '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px">';
        html += '<div><span style="font-weight:600;font-size:13px">' + escAi(p.name) + '</span>';
        html += ' <span style="font-size:11px;color:var(--text3);background:var(--border);padding:2px 6px;border-radius:3px">' + escAi(catName) + '</span>';
        if (isGlobal) html += ' <span style="font-size:11px;color:var(--info)">[全局默认]</span>';
        html += '</div>';
        html += '<div style="display:flex;gap:4px">';
        html += '<button class="btn btn-sm btn-ghost" onclick="editPromptPreset(\'' + escAi(p.name) + '\')"><img src="/icons/ic_edit.svg" alt="" class="icon-sm"> 编辑</button>';
        html += '<button class="btn btn-sm btn-ghost" onclick="setGlobalDefault(\'' + escAi(p.name) + '\')" title="设为全局默认"><img src="/icons/ic_star.svg" alt="" class="icon-sm"> 默认</button>';
        html += '<button class="btn btn-sm btn-ghost" onclick="deletePromptPreset(\'' + escAi(p.name) + '\')" style="color:var(--danger)"><img src="/icons/ic_delete.svg" alt="" class="icon-sm"> 删除</button>';
        html += '</div></div>';
        html += '<div style="font-size:12px;color:var(--text3);max-height:60px;overflow:hidden;white-space:pre-wrap">' + escAi(p.content.substring(0, 200)) + (p.content.length > 200 ? '...' : '') + '</div>';
        html += '</div>';
    });
    listEl.innerHTML = html;
}

/** 渲染各分类的默认预设选择器。 */
function renderCategoryDefaults(): void {
    var el = document.getElementById('ai-category-defaults');
    if (!el) return;
    var html = '';
    aiPromptCategories.forEach(function(cat: any): void {
        var curDefault = aiDefaultsByCat[cat.key] || '';
        html += '<div class="setting-row" style="padding:4px 0">';
        html += '<div class="setting-info"><div class="setting-name">' + escAi(cat.name) + '</div></div>';
        html += '<div class="setting-control">';
        html += '<select onchange="setCategoryDefault(\'' + cat.key + '\', this.value)" style="padding:4px 8px;border:1px solid var(--border);border-radius:4px;background:var(--glass);color:var(--text);font-size:12px;min-width:160px">';
        html += '<option value="">无</option>';
        aiPrompts.forEach(function(p: any): void {
            var sel = curDefault === p.name ? ' selected' : '';
            html += '<option value="' + escAi(p.name) + '"' + sel + '>' + escAi(p.name) + '</option>';
        });
        html += '</select>';
        html += '</div></div>';
    });
    el.innerHTML = html;
}

/** 打开「新建预设」编辑器（清空表单 + 填充分类下拉）。 */
function showPromptEditor(): void {
    var editor = document.getElementById('ai-prompt-editor') as HTMLElement;
    (document.getElementById('ai-prompt-edit-mode') as HTMLInputElement).value = 'add';
    document.getElementById('ai-prompt-editor-title')!.innerHTML = '<img src="/icons/ic_doc.svg" alt="" class="icon-sm"> 新建提示词预设';
    (document.getElementById('ai-prompt-name') as HTMLInputElement).value = '';
    (document.getElementById('ai-prompt-name') as HTMLInputElement).disabled = false;
    (document.getElementById('ai-prompt-content') as HTMLTextAreaElement).value = '';

    var catSel = document.getElementById('ai-prompt-category') as HTMLSelectElement;
    catSel.innerHTML = '';
    aiPromptCategories.forEach(function(c: any): void {
        var opt = document.createElement('option');
        opt.value = c.key;
        opt.textContent = c.name;
        catSel.appendChild(opt);
    });

    editor.style.display = 'flex';
}

/**
 * 打开「编辑预设」编辑器（按名称定位并回填）。
 * @param name 预设名称
 */
function editPromptPreset(name: string): void {
    var p = aiPrompts.find(function(x: any): boolean { return x.name === name; });
    if (!p) return;
    var editor = document.getElementById('ai-prompt-editor') as HTMLElement;
    (document.getElementById('ai-prompt-edit-mode') as HTMLInputElement).value = 'update';
    document.getElementById('ai-prompt-editor-title')!.innerHTML = '<img src="/icons/ic_edit.svg" alt="" class="icon-sm"> 编辑: ' + escAi(name);
    (document.getElementById('ai-prompt-name') as HTMLInputElement).value = p.name;
    (document.getElementById('ai-prompt-name') as HTMLInputElement).disabled = true;
    (document.getElementById('ai-prompt-content') as HTMLTextAreaElement).value = p.content;

    var catSel = document.getElementById('ai-prompt-category') as HTMLSelectElement;
    catSel.innerHTML = '';
    aiPromptCategories.forEach(function(c: any): void {
        var opt = document.createElement('option');
        opt.value = c.key;
        opt.textContent = c.name;
        if (c.key === p.category) (opt as HTMLOptionElement).selected = true;
        catSel.appendChild(opt);
    });

    editor.style.display = 'flex';
}

/** 关闭提示词编辑器（点击遮罩或显式调用；点面板内部不关）。 */
function closePromptEditor(event?: MouseEvent): void {
    if (event && event.target && (event.target as HTMLElement).id !== 'ai-prompt-editor') return;
    (document.getElementById('ai-prompt-editor') as HTMLElement).style.display = 'none';
}

/** 保存提示词预设（add / update 由 edit-mode 决定），成功后重载列表。 */
function savePromptPreset(): void {
    var mode = (document.getElementById('ai-prompt-edit-mode') as HTMLInputElement).value;
    var name = (document.getElementById('ai-prompt-name') as HTMLInputElement).value.trim();
    var content = (document.getElementById('ai-prompt-content') as HTMLTextAreaElement).value;
    var category = (document.getElementById('ai-prompt-category') as HTMLSelectElement).value;

    if (!name) { showToast('预设名称不能为空', 'error'); return; }

    var body = {action: mode === 'update' ? 'update' : 'add', name: name, content: content, category: category};
    aiApi('/api/ai/prompts', {method: 'POST', body: body}).then(function(r: any): void {
        if (r.success) {
            showToast(mode === 'update' ? '预设已更新' : '预设已创建', 'success');
            closePromptEditor();
            loadAiPrompts();
        } else {
            showToast(r.error || '保存失败', 'error');
        }
    });
}

/**
 * 删除提示词预设（需确认），成功后重载列表。
 * @param name 预设名称
 */
function deletePromptPreset(name: string): void {
    if (!confirm('确定删除预设 "' + name + '"？')) return;
    aiApi('/api/ai/prompts', {method: 'POST', body: {action: 'delete', name: name}}).then(function(r: any): void {
        if (r.success) {
            showToast('预设已删除', 'success');
            loadAiPrompts();
        } else {
            showToast(r.error || '删除失败', 'error');
        }
    });
}

/**
 * 设为全局默认预设，成功后重载列表。
 * @param name 预设名称
 */
function setGlobalDefault(name: string): void {
    aiApi('/api/ai/prompts', {method: 'POST', body: {action: 'set_default', name: name}}).then(function(r: any): void {
        if (r.success) {
            showToast('已设为全局默认', 'success');
            loadAiPrompts();
        }
    });
}

/**
 * 设置某分类的默认预设，成功后重载列表。
 * @param category 分类 key
 * @param name 预设名称（空串表示「无」）
 */
function setCategoryDefault(category: string, name: string): void {
    aiApi('/api/ai/prompts', {method: 'POST', body: {action: 'set_default_by_category', category: category, name: name}}).then(function(r: any): void {
        if (r.success) {
            showToast('分类默认已更新', 'success');
            loadAiPrompts();
        }
    });
}

/**
 * HTML 转义（用于把不可信文本插入 innerHTML）。
 * @param s 任意值（null/undefined 视作空串）
 */
function escAi(s: any): string {
    var d = document.createElement('div');
    d.appendChild(document.createTextNode(String(s == null ? '' : s)));
    return d.innerHTML;
}

window.initAiSettings = initAiSettings;
window.loadAiProviders = loadAiProviders;
window.loadAiConfig = loadAiConfig;
window.renderAiConfig = renderAiConfig;
window.renderAiProviderSelect = renderAiProviderSelect;
window.onAiProviderChange = onAiProviderChange;
window.toggleAiTranslateEnabled = toggleAiTranslateEnabled;
window.addAiConfig = addAiConfig;
window.deleteAiConfig = deleteAiConfig;
window.onAiFieldChange = onAiFieldChange;
window.saveAiConfig = saveAiConfig;
window.testAiConnection = testAiConnection;
window.loadAiPrompts = loadAiPrompts;
window.showPromptEditor = showPromptEditor;
window.editPromptPreset = editPromptPreset;
window.closePromptEditor = closePromptEditor;
window.savePromptPreset = savePromptPreset;
window.deletePromptPreset = deletePromptPreset;
window.setGlobalDefault = setGlobalDefault;
window.setCategoryDefault = setCategoryDefault;
window.loadAiProofOptions = loadAiProofOptions;
window.saveAiProofOptions = saveAiProofOptions;
window.toggleAiProofCompact = toggleAiProofCompact;
window.toggleAiProofErrorsOnly = toggleAiProofErrorsOnly;
window.onAiProofReasoningChange = onAiProofReasoningChange;

// ===== 独立 AI 设置页自初始化 =====
// 旧版依赖 monolithic settings.html 的 switchSettingTab('ai') 触发；
// 拆分为独立页后 transcode.js 不再加载，需在此页自行 bootstrap，否则下拉框为空、拉不出来。
(function () {
    if (!document.getElementById('ai-provider-select')) return;
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initAiSettings);
    } else {
        initAiSettings();
    }
})();

// ===== AI 校对优化选项 =====
// 内存状态（加载后用于 UI 回显，保存时直接 POST 到后端）
/** 校对优化选项内存状态（batch_size/compact_prompt/errors_only/reasoning_mode/max_tokens）。 */
var aiProofOptions: any = {batch_size: 30, compact_prompt: false, errors_only: false,
                      reasoning_mode: 'low', max_tokens: 65536};
/** 批次大小可选值。 */
var aiProofBatchChoices: any[] = [10, 20, 30, 40, 60, 80, 100];
/** 思考模式可选值。 */
var aiProofReasoningChoices: any[] = ['auto', 'disabled', 'low', 'medium', 'high'];
/** 思考模式的展示文案。 */
var AI_PROOF_REASONING_LABEL: any = {
    'auto': '模型默认（可能消耗大量思考 token）',
    'disabled': '关闭思考（最快、最省 token）',
    'low': '低强度思考（推荐）',
    'medium': '中等强度思考',
    'high': '高强度思考'
};

/** 拉取校对优化选项并渲染。 */
function loadAiProofOptions(): void {
    fetch('/api/ai/proofread_options')
        .then(function(r: Response): any { return r.json(); })
        .then(function(data: any): void {
            if (!data.success) return;
            aiProofOptions = data.options || aiProofOptions;
            aiProofBatchChoices = data.batch_choices || aiProofBatchChoices;
            aiProofReasoningChoices = data.reasoning_choices || aiProofReasoningChoices;
            renderAiProofOptions();
        });
}

/** 渲染校对优化选项控件（批次大小 / 思考模式 / 输出上限 / 两个开关）。 */
function renderAiProofOptions(): void {
    // 批次大小下拉
    var sel = document.getElementById('ai-proof-batch') as HTMLSelectElement | null;
    if (sel) {
        sel.innerHTML = '';
        aiProofBatchChoices.forEach(function(n: any): void {
            var opt = document.createElement('option');
            opt.value = n;
            opt.textContent = n + ' 段';
            sel!.appendChild(opt);
        });
        sel.value = aiProofOptions.batch_size;
    }
    // 思考模式下拉
    var selR = document.getElementById('ai-proof-reasoning') as HTMLSelectElement | null;
    if (selR) {
        selR.innerHTML = '';
        aiProofReasoningChoices.forEach(function(v: any): void {
            var opt = document.createElement('option');
            opt.value = v;
            opt.textContent = AI_PROOF_REASONING_LABEL[v] || v;
            selR!.appendChild(opt);
        });
        selR.value = aiProofOptions.reasoning_mode;
        onAiProofReasoningChange();
    }
    // 输出上限输入
    var mt = document.getElementById('ai-proof-max-tokens') as HTMLInputElement | null;
    if (mt) mt.value = aiProofOptions.max_tokens;
    // 开关同步：使用 checkbox 的 checked 属性
    var swC = document.getElementById('sw-ai-proof-compact') as HTMLInputElement | null;
    if (swC) swC.checked = !!aiProofOptions.compact_prompt;
    var swE = document.getElementById('sw-ai-proof-errors-only') as HTMLInputElement | null;
    if (swE) swE.checked = !!aiProofOptions.errors_only;
}

/** 思考模式变更 → 更新内存并刷新提示文案。 */
function onAiProofReasoningChange(): void {
    var selR = document.getElementById('ai-proof-reasoning') as HTMLSelectElement | null;
    var rm = selR ? selR.value : 'low';
    var hint = document.getElementById('ai-proof-reasoning-hint');
    if (hint) {
        hint.textContent = rm === 'disabled'
            ? '适合已能基本满意的结果：完全关闭思考，速度最快、token 最省。'
            : rm === 'low'
                ? '推荐：保留必要思考又显著减少 token 消耗。'
                : rm === 'auto'
                    ? '交给模型默认，注意推理类模型可能消耗大量 token 甚至输出为空。'
                    : '思考越强质量越高但 token/耗时增加。';
    }
    aiProofOptions.reasoning_mode = rm;
}

/** 「紧凑提示词」开关变更 → 写回内存。 */
function toggleAiProofCompact(): void {
    var swC = document.getElementById('sw-ai-proof-compact') as HTMLInputElement | null;
    aiProofOptions.compact_prompt = swC ? swC.checked : false;
}

/** 「仅报错」开关变更 → 写回内存。 */
function toggleAiProofErrorsOnly(): void {
    var swE = document.getElementById('sw-ai-proof-errors-only') as HTMLInputElement | null;
    aiProofOptions.errors_only = swE ? swE.checked : false;
}

/** 从 UI 同步最新值后保存校对优化选项到后端。 */
function saveAiProofOptions(): void {
    // 从 UI 同步最新值（用户可能直接改了下拉或开关）
    var sel = document.getElementById('ai-proof-batch') as HTMLSelectElement | null;
    if (sel) aiProofOptions.batch_size = parseInt(sel.value, 10) || 30;
    var selR = document.getElementById('ai-proof-reasoning') as HTMLSelectElement | null;
    if (selR) aiProofOptions.reasoning_mode = selR.value;
    var mt = document.getElementById('ai-proof-max-tokens') as HTMLInputElement | null;
    if (mt) aiProofOptions.max_tokens = parseInt(mt.value, 10) || 65536;
    var swC = document.getElementById('sw-ai-proof-compact') as HTMLInputElement | null;
    if (swC) aiProofOptions.compact_prompt = swC.checked;
    var swE = document.getElementById('sw-ai-proof-errors-only') as HTMLInputElement | null;
    if (swE) aiProofOptions.errors_only = swE.checked;
    aiApi('/api/ai/proofread_options', {method: 'POST', body: aiProofOptions}).then(function(r: any): void {
        if (r.success) {
            showToast('AI 校对优化设置已保存', 'success');
            if (r.options) { aiProofOptions = r.options; renderAiProofOptions(); }
        } else {
            showToast('保存失败: ' + (r.error || ''), 'error');
        }
    });
}
