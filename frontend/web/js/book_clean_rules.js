/**
 * book_clean_rules.ts — `frontend/web/js/book_clean_rules.js` 的 TypeScript 源（唯一事实源）。
 *
 * 编译产物原地覆盖 `frontend/web/js/book_clean_rules.js`，文件名/路径不变。
 * 加载点：`settings.html:2475`、`settings_books.html:467`。
 *
 * 跨文件依赖（运行期，由 books_manage.js 提供）：
 *  - `booksApi(url, options?)`（books_manage.js:40）
 *  - `booksShowToast(msg, type?)`（books_manage.js:64）
 *  - `booksEscapeHTML(s)`（books_manage.js:75）
 *    三者均为**顶层 function 声明**（`module:"none"` 共享 script 作用域 → 天然全局标识符）。
 *    它们在 `globals.d.ts` 中**尚未登记**，但因 `strict:false` + `noImplicitAny:false`，
 *    `tsc` 不会对未声明全局报错；本文件按契约补齐登记（仅 `function` 形态，见报告 §2）。
 *
 * 迁移策略（token 级等价优先，**纯数据/规则模块**）：
 *  - 本文件是**顶层声明型**（不是 IIFE）：顶层 `var _bcrStore` / `var _bcrRule` /
 *    `var _bcrLoaded` / `var BCR_CHIP_FIELDS` + 一批顶层 `function`。这些在
 *    `module:"none"` 下**本身就是全局标识符** → `globals.d.ts` **绝不能**再写顶层
 *    `var X`（会 TS2300 Duplicate identifier）；只补 `Window.X`（供内联 `onclick` 形态访问）。
 *  - **只加最小类型标注，不"优化"结构**：`_bcrStore` / `_bcrRule` 用 `any`
 *    （原为对象字面量的隐式形状，改写成 interface 会破坏 token 等价且非必要）；
 *    `BCR_CHIP_FIELDS` 保持 `var ... = [...]` 字面量数组形态（不改 `const`/`readonly`）。
 *  - 所有 `onclick="bcrXxx(...)"` 内联串（含 `\'\'` 转义）**逐字节保留**。
 */
var _bcrStore = { active_id: '', presets: [] };
var _bcrRule = null; // 当前编辑中的规则副本（含 id/name）
var _bcrLoaded = false;
var BCR_CHIP_FIELDS = ['strip_fields', 'genre_brackets', 'author_seps'];
// ============ 加载与渲染 ============
function loadCleanRules(force) {
    if (_bcrLoaded && !force)
        return;
    return booksApi('/api/book_clean/presets').then(function (data) {
        if (data.error) {
            booksShowToast('加载清洗规则失败: ' + data.error, 'error');
            return;
        }
        _bcrStore = data;
        _bcrLoaded = true;
        var target = _bcrRule && _bcrRule.id ? _bcrRule.id : _bcrStore.active_id;
        bcrSelectRule(target);
        bcrBindInputs();
    }).catch(function (e) {
        booksShowToast('加载清洗规则失败: ' + e.message, 'error');
    });
}
function bcrSelectRule(id) {
    var found = null;
    _bcrStore.presets.forEach(function (p) { if (p.id === id)
        found = p; });
    if (!found)
        found = _bcrStore.presets[0];
    _bcrRule = found ? JSON.parse(JSON.stringify(found)) : null;
    bcrRenderPresetSelect();
    bcrRenderForm();
}
function bcrRenderPresetSelect() {
    var sel = document.getElementById('bcr-preset');
    if (!sel)
        return;
    sel.innerHTML = _bcrStore.presets.map(function (p) {
        var star = p.id === _bcrStore.active_id ? '★ ' : '';
        return '<option value="' + p.id + '">' + star + booksEscapeHTML(p.name) + '</option>';
    }).join('');
    if (_bcrRule)
        sel.value = _bcrRule.id;
    var hint = document.getElementById('bcr-active-hint');
    if (hint) {
        var isActive = _bcrRule && _bcrRule.id === _bcrStore.active_id;
        hint.textContent = isActive ? '当前预设已是默认（★）' : '★ 为批量工作区的默认规则';
    }
}
function bcrRenderForm() {
    if (!_bcrRule)
        return;
    BCR_CHIP_FIELDS.forEach(bcrRenderChips);
    bcrRenderKeywords();
    bcrRenderSizeRules();
    bcrSetChecked('bcr-genre-anywhere', _bcrRule.genre_bracket_anywhere);
    bcrSetChecked('bcr-size-enabled', _bcrRule.size_tag_enabled);
    bcrSetValue('bcr-author-maxlen', _bcrRule.author_max_len);
    bcrSetValue('bcr-default-genre', _bcrRule.default_genre);
    bcrSetValue('bcr-default-author', _bcrRule.default_author);
    bcrSetValue('bcr-trim-chars', _bcrRule.title_trim_chars);
    bcrSetValue('bcr-strip-regex', (_bcrRule.strip_regex || []).join('\n'));
    document.querySelectorAll('input[name="bcr-kwmode"]').forEach(function (radio) {
        radio.checked = radio.value === (_bcrRule.keyword_mode || 'fallback');
    });
}
function bcrSetValue(id, value) {
    var el = document.getElementById(id);
    if (el)
        el.value = value == null ? '' : value;
}
function bcrSetChecked(id, value) {
    var el = document.getElementById(id);
    if (el)
        el.checked = !!value;
}
// ============ chips 编辑 ============
function bcrRenderChips(field) {
    var box = document.getElementById('bcr-chips-' + field);
    if (!box || !_bcrRule)
        return;
    var arr = _bcrRule[field] || [];
    if (!arr.length) {
        box.innerHTML = '<span class="bcr-empty-chip">（空）</span>';
        return;
    }
    box.innerHTML = arr.map(function (v, i) {
        return '<span class="bcr-chip">' + booksEscapeHTML(v) +
            '<b onclick="bcrRemoveChip(\'' + field + '\',' + i + ')" title="移除">×</b></span>';
    }).join('');
}
function bcrRemoveChip(field, index) {
    if (!_bcrRule)
        return;
    _bcrRule[field].splice(index, 1);
    bcrRenderChips(field);
}
function bcrAddChip(field) {
    var input = document.getElementById('bcr-add-' + field);
    if (!input || !_bcrRule)
        return;
    var value = (input.value || '').trim();
    if (!value)
        return;
    if (field === 'genre_brackets' && value.length !== 2) {
        booksShowToast('括号必须是一对符号，例如 【】', 'error');
        return;
    }
    _bcrRule[field] = _bcrRule[field] || [];
    if (_bcrRule[field].indexOf(value) < 0)
        _bcrRule[field].push(value);
    input.value = '';
    bcrRenderChips(field);
}
function bcrBindInputs() {
    BCR_CHIP_FIELDS.forEach(function (field) {
        var input = document.getElementById('bcr-add-' + field);
        if (!input || input.dataset.bound)
            return;
        input.dataset.bound = '1';
        input.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') {
                e.preventDefault();
                bcrAddChip(field);
            }
        });
    });
}
// ============ 关键词映射 ============
function bcrRenderKeywords() {
    var box = document.getElementById('bcr-keyword-rows');
    if (!box || !_bcrRule)
        return;
    var rows = _bcrRule.keyword_genres || [];
    if (!rows.length) {
        box.innerHTML = '<span class="bcr-empty-chip">（未配置映射）</span>';
        return;
    }
    box.innerHTML = rows.map(function (item, i) {
        return '<div class="bcr-row">' +
            '<input class="bcr-input" value="' + booksEscapeHTML(item.keyword) + '" placeholder="关键词"' +
            ' onchange="bcrEditKeyword(' + i + ',\'keyword\',this.value)">' +
            '<span style="color:var(--text3);">→</span>' +
            '<input class="bcr-input" value="' + booksEscapeHTML(item.genre) + '" placeholder="题材"' +
            ' onchange="bcrEditKeyword(' + i + ',\'genre\',this.value)">' +
            '<span class="bcr-del" onclick="bcrRemoveKeyword(' + i + ')" title="删除">×</span></div>';
    }).join('');
}
function bcrEditKeyword(index, key, value) {
    if (!_bcrRule || !_bcrRule.keyword_genres[index])
        return;
    _bcrRule.keyword_genres[index][key] = (value || '').trim();
}
function bcrAddKeyword() {
    if (!_bcrRule)
        return;
    _bcrRule.keyword_genres = _bcrRule.keyword_genres || [];
    _bcrRule.keyword_genres.push({ keyword: '', genre: '' });
    bcrRenderKeywords();
}
function bcrRemoveKeyword(index) {
    if (!_bcrRule)
        return;
    _bcrRule.keyword_genres.splice(index, 1);
    bcrRenderKeywords();
}
// ============ 体积分档 ============
function bcrRenderSizeRules() {
    var box = document.getElementById('bcr-size-rows');
    if (!box || !_bcrRule)
        return;
    var rows = _bcrRule.size_rules || [];
    box.innerHTML = rows.map(function (item, i) {
        var isLast = Number(item.max_kb) <= 0;
        return '<div class="bcr-row">' +
            '<input class="bcr-input" type="number" min="0" style="max-width:100px;"' +
            ' value="' + (isLast ? '' : item.max_kb) + '" placeholder="以上全部"' +
            ' onchange="bcrEditSizeRule(' + i + ',\'max_kb\',this.value)">' +
            '<span style="color:var(--text3);font-size:11px;white-space:nowrap;">KB 以下 →</span>' +
            '<input class="bcr-input" value="' + booksEscapeHTML(item.tag) + '" placeholder="标签名"' +
            ' onchange="bcrEditSizeRule(' + i + ',\'tag\',this.value)">' +
            '<span class="bcr-del" onclick="bcrRemoveSizeRule(' + i + ')" title="删除">×</span></div>';
    }).join('');
}
function bcrEditSizeRule(index, key, value) {
    if (!_bcrRule || !_bcrRule.size_rules[index])
        return;
    _bcrRule.size_rules[index][key] = key === 'max_kb' ? (Number(value) || 0) : (value || '').trim();
}
function bcrAddSizeRule() {
    if (!_bcrRule)
        return;
    _bcrRule.size_rules = _bcrRule.size_rules || [];
    _bcrRule.size_rules.push({ max_kb: 0, tag: '' });
    bcrRenderSizeRules();
}
function bcrRemoveSizeRule(index) {
    if (!_bcrRule)
        return;
    _bcrRule.size_rules.splice(index, 1);
    bcrRenderSizeRules();
}
// ============ 收集与保存 ============
function bcrCollect() {
    if (!_bcrRule)
        return null;
    var mode = document.querySelector('input[name="bcr-kwmode"]:checked');
    var regexText = (document.getElementById('bcr-strip-regex') || {}).value || '';
    return {
        name: _bcrRule.name,
        strip_fields: _bcrRule.strip_fields || [],
        strip_regex: regexText.split('\n').map(function (s) { return s.trim(); }).filter(Boolean),
        genre_brackets: _bcrRule.genre_brackets || [],
        genre_bracket_anywhere: !!(document.getElementById('bcr-genre-anywhere') || {}).checked,
        author_seps: _bcrRule.author_seps || [],
        author_max_len: Number((document.getElementById('bcr-author-maxlen') || {}).value) || 20,
        keyword_genres: (_bcrRule.keyword_genres || []).filter(function (x) { return x.keyword && x.genre; }),
        keyword_mode: mode ? mode.value : 'fallback',
        size_tag_enabled: !!(document.getElementById('bcr-size-enabled') || {}).checked,
        size_rules: (_bcrRule.size_rules || []).filter(function (x) { return x.tag; }),
        default_genre: ((document.getElementById('bcr-default-genre') || {}).value || '未知').trim(),
        default_author: ((document.getElementById('bcr-default-author') || {}).value || '未知').trim(),
        title_trim_chars: (document.getElementById('bcr-trim-chars') || {}).value || ' -_.'
    };
}
function bcrSave() {
    if (!_bcrRule)
        return;
    var rule = bcrCollect();
    booksApi('/api/book_clean/presets/' + _bcrRule.id, { method: 'PUT', body: { rule: rule } })
        .then(function (data) {
        if (data.error) {
            booksShowToast('保存失败: ' + data.error, 'error');
            return;
        }
        booksShowToast('规则已保存');
        _bcrRule = null;
        loadCleanRules(true);
    }).catch(function (e) { booksShowToast('保存失败: ' + e.message, 'error'); });
}
function bcrSwitchPreset(id) {
    bcrSelectRule(id);
}
async function bcrCreate(copyCurrent) {
    var name = await uiPrompt({
        title: copyCurrent ? '复制为新规则' : '新建清洗规则',
        desc: '规则名称',
        defaultValue: copyCurrent && _bcrRule ? _bcrRule.name + ' 副本' : ''
    });
    if (name === null)
        return;
    var body = { name: (name || '').trim() };
    if (copyCurrent)
        body.rule = bcrCollect();
    booksApi('/api/book_clean/presets', { method: 'POST', body: body }).then(function (data) {
        if (data.error) {
            booksShowToast('新建失败: ' + data.error, 'error');
            return;
        }
        booksShowToast('已新建规则');
        _bcrRule = { id: data.preset.id };
        loadCleanRules(true);
    }).catch(function (e) { booksShowToast('新建失败: ' + e.message, 'error'); });
}
function bcrDelete() {
    if (!_bcrRule)
        return;
    if (!confirm('确认删除规则「' + _bcrRule.name + '」？'))
        return;
    booksApi('/api/book_clean/presets/' + _bcrRule.id, { method: 'DELETE' }).then(function (data) {
        if (data.error) {
            booksShowToast(data.error, 'error');
            return;
        }
        booksShowToast('已删除');
        _bcrRule = null;
        loadCleanRules(true);
    }).catch(function (e) { booksShowToast('删除失败: ' + e.message, 'error'); });
}
function bcrSetActive() {
    if (!_bcrRule)
        return;
    booksApi('/api/book_clean/presets/' + _bcrRule.id + '/active', { method: 'POST' }).then(function (data) {
        if (data.error) {
            booksShowToast(data.error, 'error');
            return;
        }
        _bcrStore.active_id = _bcrRule.id;
        booksShowToast('已设为默认规则');
        bcrRenderPresetSelect();
    }).catch(function (e) { booksShowToast('设置失败: ' + e.message, 'error'); });
}
// ============ 试算 ============
function bcrTrial() {
    var text = (document.getElementById('bcr-samples') || {}).value || '';
    var samples = text.split('\n').map(function (line) {
        line = line.trim();
        if (!line)
            return null;
        var parts = line.split('|');
        var name = parts[0].trim();
        var kb = parts.length > 1 ? Number(parts[1]) : NaN;
        return { name: name, size: isNaN(kb) ? null : Math.round(kb * 1024) };
    }).filter(Boolean);
    if (!samples.length) {
        booksShowToast('请先填写示例文件名', 'error');
        return;
    }
    booksApi('/api/book_clean/trial', { method: 'POST', body: { rule: bcrCollect(), samples: samples } })
        .then(function (data) {
        if (data.error) {
            booksShowToast(data.error, 'error');
            return;
        }
        bcrRenderTrial(data.items || []);
    }).catch(function (e) { booksShowToast('试算失败: ' + e.message, 'error'); });
}
function bcrRenderTrial(items) {
    var box = document.getElementById('bcr-trial-result');
    if (!box)
        return;
    if (!items.length) {
        box.innerHTML = '<div class="bcr-empty-chip">无结果</div>';
        return;
    }
    box.innerHTML = '<table><thead><tr><th>原文件名</th><th>题材</th><th>作者</th><th>书名</th><th>标签</th></tr></thead><tbody>' +
        items.map(function (r) {
            return '<tr><td style="color:var(--text3);">' + booksEscapeHTML(r.input) + '</td>' +
                '<td>' + booksEscapeHTML(r.genres.join(' / ')) + '</td>' +
                '<td>' + booksEscapeHTML(r.author) + '</td>' +
                '<td><b>' + booksEscapeHTML(r.title) + '</b></td>' +
                '<td>' + booksEscapeHTML(r.tags.join(' / ')) + '</td></tr>';
        }).join('') + '</tbody></table>';
}
