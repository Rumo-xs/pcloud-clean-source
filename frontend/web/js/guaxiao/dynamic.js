/**
 * guaxiao/dynamic.js - 动态图生成（单视频/批量/组管理/预览/导出）
 * 拆分自原 guaxiao.js，保持全局函数作用域供 HTML onclick 直接调用
 */

/* ===== 动态图：单个生成 / 预览 ===== */
function generateDynamicForVideo(vidId, group) {
    if (!vidId) return;
    group = group || '1';
    showToast('正在生成动态图（组 ' + group + '）...', 'info');
    guaxiaoApi('/api/guaxiao/generate_dynamic/' + encodeURIComponent(vidId), {
        method: 'POST',
        body: {frame_count: 10, fps: 8, position_percent: 50, fmt: 'webp', group: group}
    }).then(function(r) {
        if (r.success) {
            showToast('动态图已生成（组 ' + group + '）');
            loadGuaxiaoTable(false);
        } else {
            showToast(r.error || '生成失败', 'error');
        }
    }).catch(function(e) { showToast(e.message || '生成失败', 'error'); });
}

// 动态图预览状态：当前视频的全部组及展示中的组索引
var _gxPreviewState = { vidId: '', groups: [], currentIdx: 0 };

window._gxShowDynamicByVid = function(vidId) {
    if (!vidId) return;
    var modal = document.getElementById('gx-dynamic-preview-modal');
    if (!modal) { showToast('预览弹窗未找到，请刷新页面', 'error'); return; }
    var tabsEl = document.getElementById('gx-dyn-preview-tabs');
    var imgEl = document.getElementById('gx-dyn-preview-img');
    var statusEl = document.getElementById('gx-dyn-preview-status');
    if (tabsEl) tabsEl.innerHTML = '';
    if (imgEl) imgEl.src = '';
    if (statusEl) statusEl.textContent = '加载中...';
    modal.style.display = 'flex';
    _gxPreviewState.vidId = vidId;
    _gxPreviewState.groups = [];
    _gxPreviewState.currentIdx = 0;

    guaxiaoApi('/api/guaxiao/dynamic_groups/' + encodeURIComponent(vidId)).then(function(r) {
        if (!r.success || !Array.isArray(r.groups) || r.groups.length === 0) {
            if (statusEl) statusEl.textContent = '无动态图，点击单元格可生成';
            return;
        }
        _gxPreviewState.groups = r.groups;
        // 默认展示当前激活组（若存在），否则展示第一组
        var startIdx = 0;
        for (var i = 0; i < r.groups.length; i++) {
            if (r.groups[i].group === _gxtbl.activeDynamicGroup) { startIdx = i; break; }
        }
        _gxPreviewState.currentIdx = startIdx;
        _gxRenderPreviewTabs();
        _gxShowPreviewGroup(startIdx);
    }).catch(function(e) {
        if (statusEl) statusEl.textContent = '加载失败: ' + (e.message || '请求异常');
    });
};

function _gxRenderPreviewTabs() {
    var tabsEl = document.getElementById('gx-dyn-preview-tabs');
    if (!tabsEl) return;
    var groups = _gxPreviewState.groups;
    if (groups.length <= 1) { tabsEl.innerHTML = ''; tabsEl.style.display = 'none'; return; }
    tabsEl.style.display = 'flex';
    var html = '';
    groups.forEach(function(g, i) {
        var cls = 'gx-dyn-preview-tab' + (i === _gxPreviewState.currentIdx ? ' active' : '');
        var label = '组 ' + _gxEscapeHTML(g.group) + (g.exists ? '' : ' (无)');
        html += '<span class="' + cls + '" onclick="switchDynamicPreviewGroup(' + i + ')">' + label + '</span>';
    });
    tabsEl.innerHTML = html;
}

function _gxShowPreviewGroup(idx) {
    var groups = _gxPreviewState.groups;
    if (idx < 0 || idx >= groups.length) return;
    _gxPreviewState.currentIdx = idx;
    var g = groups[idx];
    var imgEl = document.getElementById('gx-dyn-preview-img');
    var statusEl = document.getElementById('gx-dyn-preview-status');
    var url = g.url;
    // 追加时间戳避免缓存
    url += (url.indexOf('?') >= 0 ? '&' : '?') + 'v=' + Date.now();
    if (imgEl) {
        imgEl.src = url;
        imgEl.onerror = function() {
            if (statusEl) statusEl.textContent = '组 ' + g.group + ' 动态图不存在或加载失败';
            imgEl.style.display = 'none';
        };
        imgEl.onload = function() {
            imgEl.style.display = '';
            if (statusEl) statusEl.textContent = '组 ' + g.group;
        };
    }
    _gxRenderPreviewTabs();
}

function switchDynamicPreviewGroup(idx) {
    _gxShowPreviewGroup(idx);
}

function closeDynamicPreviewModal(e) {
    if (e && e.target !== e.currentTarget) return;
    var modal = document.getElementById('gx-dynamic-preview-modal');
    if (modal) modal.style.display = 'none';
}

/* ===== 动态图表头下拉菜单 ===== */
window._gxToggleDynamicMenu = function(evt) {
    if (!evt) return;
    evt.stopPropagation();
    evt.preventDefault();

    var target = evt.target;
    if (target && target.closest) {
        // 命中菜单内任意带 data-action 的元素（含组管理子菜单的按钮）
        var actionEl = target.closest('#gx-dynamic-menu [data-action]');
        if (actionEl) {
            var action = actionEl.getAttribute('data-action');
            var menu = document.getElementById('gx-dynamic-menu');
            if (action === 'generate') {
                if (menu) menu.classList.remove('show');
                openDynamicBatchModal();
                return;
            } else if (action === 'toggle') {
                _gxtbl.showDynamic = !_gxtbl.showDynamic;
                if (menu) menu.classList.remove('show');
                loadGuaxiaoTable(false);
                return;
            } else if (action === 'add-group') {
                addDynamicGroup();
                return;
            } else if (action === 'switch-group') {
                switchDynamicGroup(actionEl.getAttribute('data-group'));
                return;
            } else if (action === 'delete-group') {
                deleteDynamicGroup(actionEl.getAttribute('data-group'));
                return;
            } else if (action === 'noop') {
                // 点击组管理区域空白处，保持菜单打开
                return;
            }
        }
    }

    var menu = document.getElementById('gx-dynamic-menu');
    if (!menu) return;
    menu.classList.toggle('show');
    var toggle = document.getElementById('gx-dynamic-menu-toggle');
    if (toggle) {
        toggle.textContent = _gxtbl.showDynamic ? '✓ 显示动态图缩略图' : '显示动态图缩略图';
        if (_gxtbl.showDynamic) toggle.classList.add('checked'); else toggle.classList.remove('checked');
    }
    // 菜单展开时刷新组列表，确保高亮与当前激活组一致
    if (menu.classList.contains('show')) renderDynamicGroupList();
};

// 点击外部关闭动态图菜单
document.addEventListener('click', function(e) {
    var menu = document.getElementById('gx-dynamic-menu');
    if (!menu || !menu.classList.contains('show')) return;
    var header = document.querySelector('.gx-dynamic-header');
    if (header && !header.contains(e.target)) {
        menu.classList.remove('show');
    }
});

/* ===== 动态图组管理（多组） ===== */
// 拉取全局组配置并同步本地状态与 UI
function loadDynamicGroupsConfig() {
    guaxiaoApi('/api/guaxiao/dynamic_groups_config').then(function(r) {
        if (r.success && Array.isArray(r.dynamic_groups) && r.dynamic_groups.length) {
            _gxtbl.dynamicGroups = r.dynamic_groups.slice();
        } else {
            _gxtbl.dynamicGroups = ['1'];
        }
        // 激活组不在列表中时回退到 '1'
        if (_gxtbl.dynamicGroups.indexOf(_gxtbl.activeDynamicGroup) < 0) {
            _gxtbl.activeDynamicGroup = '1';
        }
        renderDynamicGroupList();
        _gxSyncBatchGroupSelect();
    }).catch(function() {
        // 静默失败，保留默认 ['1']
    });
}

// 渲染组管理子菜单的组列表
function renderDynamicGroupList() {
    var listEl = document.getElementById('gx-dynamic-group-list');
    if (!listEl) return;
    var groups = _gxtbl.dynamicGroups && _gxtbl.dynamicGroups.length ? _gxtbl.dynamicGroups : ['1'];
    var active = _gxtbl.activeDynamicGroup || '1';
    var html = '';
    groups.forEach(function(g) {
        var isActive = g === active;
        var delDisabled = g === '1';
        html += '<div class="gx-dyn-group-item' + (isActive ? ' active' : '') + '">' +
            '<span class="gx-dyn-group-name">组 ' + _gxEscapeHTML(g) + '</span>' +
            '<span class="gx-dyn-group-switch' + (isActive ? ' checked' : '') + '" data-action="switch-group" data-group="' + _gxEscapeHTML(g) + '" title="切换到此组">' + (isActive ? '当前' : '切换') + '</span>' +
            '<span class="gx-dyn-group-del' + (delDisabled ? ' disabled' : '') + '" data-action="delete-group" data-group="' + _gxEscapeHTML(g) + '" title="' + (delDisabled ? '默认组不可删除' : '删除组') + '">×</span>' +
            '</div>';
    });
    listEl.innerHTML = html;
}

// 切换当前激活组并刷新表格
function switchDynamicGroup(group) {
    if (!group) return;
    if (group === _gxtbl.activeDynamicGroup) return;
    _gxtbl.activeDynamicGroup = group;
    renderDynamicGroupList();
    _gxSyncBatchGroupSelect();
    loadGuaxiaoTable(false);
}

// 内嵌输入浮层。Electron 壳不支持 window.prompt（无弹窗 + 返回 null），
// 所有需要用户输入的交互都必须走这里，不能再用 prompt。
function _gxPromptInput(title, def, cb) {
    var old = document.getElementById('gx-prompt-dlg');
    if (old) old.remove();

    var dlg = document.createElement('div');
    dlg.id = 'gx-prompt-dlg';
    dlg.style.cssText =
        'position:fixed;left:50%;top:22%;transform:translateX(-50%);z-index:2147483002;' +
        'width:min(380px,86vw);padding:14px 16px;border-radius:12px;background:rgba(20,24,40,.97);' +
        'border:1px solid rgba(120,140,255,.32);box-shadow:0 16px 44px rgba(0,0,0,.5)';
    dlg.innerHTML =
        '<div style="font-size:12.5px;opacity:.82;margin-bottom:8px"></div>' +
        '<input type="text" id="gx-prompt-input" spellcheck="false" style="width:100%;box-sizing:border-box;' +
        'padding:7px 9px;border-radius:8px;border:1px solid rgba(255,255,255,.16);' +
        'background:rgba(255,255,255,.06);color:inherit;font-size:13px">' +
        '<div style="margin-top:10px;display:flex;gap:8px;justify-content:flex-end">' +
        '<button type="button" class="btn btn-sm btn-ghost" id="gx-prompt-cancel">取消</button>' +
        '<button type="button" class="btn btn-sm btn-primary" id="gx-prompt-ok">确定</button></div>';

    var label = dlg.querySelector('div');
    label.textContent = title || '';
    document.body.appendChild(dlg);

    var input = dlg.querySelector('#gx-prompt-input');
    input.value = def || '';
    input.focus();
    input.select();

    function submit() {
        var v = input.value;
        dlg.remove();
        cb(v);
    }
    dlg.querySelector('#gx-prompt-ok').addEventListener('click', submit);
    dlg.querySelector('#gx-prompt-cancel').addEventListener('click', function () { dlg.remove(); });
    input.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { e.preventDefault(); submit(); }
        else if (e.key === 'Escape') { e.preventDefault(); dlg.remove(); }
    });
}

// 添加新组
function addDynamicGroup() {
    _gxPromptInput('新组名（仅字母 / 数字 / 下划线）', '', function (raw) {
        var name = String(raw == null ? '' : raw).trim();
        if (!name) { showToast('组名不能为空', 'error'); return; }
        if (!/^[a-zA-Z0-9_]+$/.test(name)) { showToast('组名仅允许字母/数字/下划线', 'error'); return; }
        if (_gxtbl.dynamicGroups.indexOf(name) >= 0) { showToast('组名已存在', 'error'); return; }
        guaxiaoApi('/api/guaxiao/dynamic_groups_config', {
            method: 'POST',
            body: {action: 'add', group: name}
        }).then(function(r) {
            if (r.success && Array.isArray(r.dynamic_groups)) {
                _gxtbl.dynamicGroups = r.dynamic_groups.slice();
                renderDynamicGroupList();
                _gxSyncBatchGroupSelect();
                showToast('已添加组 ' + name);
            } else {
                showToast(r.error || '添加失败', 'error');
            }
        }).catch(function(e) { showToast(e.message || '添加失败', 'error'); });
    });
}

// 删除组（默认组 1 不可删除，后端会清理所有视频该组文件）
function deleteDynamicGroup(group) {
    if (!group) return;
    if (group === '1') { showToast('默认组不可删除', 'error'); return; }
    if (!confirm('确定删除组 ' + group + '？将删除所有视频该组的动态图文件')) return;
    guaxiaoApi('/api/guaxiao/dynamic_groups_config', {
        method: 'POST',
        body: {action: 'delete', group: group}
    }).then(function(r) {
        if (r.success) {
            _gxtbl.dynamicGroups = (Array.isArray(r.dynamic_groups) ? r.dynamic_groups : ['1']).slice();
            // 若删除的是当前激活组，则切换回 '1'
            if (_gxtbl.activeDynamicGroup === group) {
                _gxtbl.activeDynamicGroup = '1';
            }
            renderDynamicGroupList();
            _gxSyncBatchGroupSelect();
            loadGuaxiaoTable(false);
            showToast('已删除组 ' + group);
        } else {
            showToast(r.error || '删除失败', 'error');
        }
    }).catch(function(e) { showToast(e.message || '删除失败', 'error'); });
}

/* ===== 批量生成动态图 ===== */
function openDynamicBatchModal() {
    var modal = document.getElementById('gx-dynamic-batch-modal');
    if (!modal) { showToast('弹窗未找到，请刷新页面重试', 'error'); return; }
    var info = document.getElementById('gx-dynamic-batch-info');
    var sel = gxGetSelectedIds();
    if (info) {
        if (sel.length > 0) {
            info.textContent = '已勾选 ' + sel.length + ' 个视频，将为这些视频生成动态图。';
            info.style.color = 'var(--accent)';
        } else {
            info.textContent = '未勾选视频，确定后将提示对当前筛选下的全部视频生成。';
            info.style.color = 'var(--text3)';
        }
    }
    // 同步目标组下拉框选项，默认选中当前激活组
    _gxSyncBatchGroupSelect();
    var status = document.getElementById('gx-dynamic-batch-status');
    if (status) status.textContent = '';
    modal.style.display = 'flex';
}

function _gxSyncBatchGroupSelect() {
    var selectEl = document.getElementById('gx-dyn-group');
    if (!selectEl) return;
    var groups = _gxtbl.dynamicGroups && _gxtbl.dynamicGroups.length ? _gxtbl.dynamicGroups : ['1'];
    var html = '';
    groups.forEach(function(g) {
        html += '<option value="' + _gxEscapeHTML(g) + '">组 ' + _gxEscapeHTML(g) + '</option>';
    });
    selectEl.innerHTML = html;
    selectEl.value = _gxtbl.activeDynamicGroup || '1';
}

function closeDynamicBatchModal(e) {
    if (e && e.target !== e.currentTarget) return;
    var modal = document.getElementById('gx-dynamic-batch-modal');
    if (modal) modal.style.display = 'none';
}

function confirmBatchGenerateDynamic() {
    var fmtEl = document.querySelector('input[name="gx-dyn-fmt"]:checked');
    var framesEl = document.getElementById('gx-dyn-frames');
    var fpsEl = document.getElementById('gx-dyn-fps');
    var posEl = document.getElementById('gx-dyn-pos');
    var groupEl = document.getElementById('gx-dyn-group');
    var status = document.getElementById('gx-dynamic-batch-status');
    if (!fmtEl || !framesEl || !fpsEl || !posEl) return;

    var frame_count = parseInt(framesEl.value, 10);
    var fps = parseInt(fpsEl.value, 10);
    var position_percent = parseInt(posEl.value, 10);
    var fmt = fmtEl.value;
    var group = (groupEl && groupEl.value) ? groupEl.value : '1';

    if (isNaN(frame_count) || frame_count < 3 || frame_count > 30) { showToast('总帧数需在 3-30 之间', 'error'); return; }
    if (isNaN(fps) || fps < 1 || fps > 20) { showToast('帧率需在 1-20 之间', 'error'); return; }
    if (isNaN(position_percent) || position_percent < 0 || position_percent > 90) { showToast('截取位置需在 0-90 之间', 'error'); return; }

    var vidIds = gxGetSelectedIds();
    var statusEl = status;
    if (vidIds.length === 0) {
        if (!confirm('未勾选视频，是否对当前筛选条件下的全部视频生成动态图（组 ' + group + '）？')) return;
        if (statusEl) { statusEl.textContent = '正在获取视频列表...'; statusEl.style.color = 'var(--text2)'; }
        var params = _gxGetQueryParams();
        params.per_page = 0;
        delete params.page;
        guaxiaoApi('/api/guaxiao/table/list', {qs: params}).then(function(r) {
            if (!r.success) { showToast(r.error || '获取视频列表失败', 'error'); return; }
            var ids = (r.rows || []).map(function(rw) { return rw.id; }).filter(Boolean);
            if (ids.length === 0) { showToast('当前筛选下无视频', 'error'); return; }
            if (statusEl) statusEl.textContent = '正在生成动态图（组 ' + group + '，' + ids.length + ' 个）...';
            _doBatchGenerateDynamic(ids, frame_count, fps, position_percent, fmt, group, statusEl);
        }).catch(function(e) { showToast(e.message || '获取视频列表失败', 'error'); });
    } else {
        if (statusEl) { statusEl.textContent = '正在生成动态图（组 ' + group + '，' + vidIds.length + ' 个）...'; statusEl.style.color = 'var(--text2)'; }
        _doBatchGenerateDynamic(vidIds, frame_count, fps, position_percent, fmt, group, statusEl);
    }
}

function _doBatchGenerateDynamic(ids, frame_count, fps, position_percent, fmt, group, statusEl) {
    guaxiaoApi('/api/guaxiao/batch_generate_dynamic', {
        method: 'POST',
        body: {
            vid_ids: ids,
            frame_count: frame_count,
            fps: fps,
            position_percent: position_percent,
            fmt: fmt,
            group: group || '1'
        }
    }).then(function(r) {
        if (r.success) {
            var failed = r.failed || 0;
            var succeeded = r.succeeded || 0;
            var total = r.total || ids.length;
            var msg = '生成完成（组 ' + (group || '1') + '）：共 ' + total + ' 个，成功 ' + succeeded + ' 个，失败 ' + failed + ' 个';
            if (statusEl) { statusEl.textContent = msg; statusEl.style.color = failed > 0 ? '#e67e22' : 'var(--accent)'; }
            showToast(msg, failed > 0 ? 'error' : 'success');
            var detailList = r.details || r.results;
            if (failed > 0 && Array.isArray(detailList)) {
                var failedList = detailList.filter(function(x) { return !x.success; });
                console.log('动态图生成失败列表:', failedList);
            }
            loadGuaxiaoTable(false);
        } else {
            if (statusEl) { statusEl.textContent = '生成失败: ' + (r.error || '未知'); statusEl.style.color = '#c0392b'; }
            showToast(r.error || '生成失败', 'error');
        }
    }).catch(function(e) {
        if (statusEl) { statusEl.textContent = '请求异常: ' + (e.message || ''); statusEl.style.color = '#c0392b'; }
        showToast(e.message || '请求异常', 'error');
    });
}

/* ===== 导出视频元数据 ===== */
function openExportModal() {
    var modal = document.getElementById('gx-export-modal');
    if (!modal) { showToast('弹窗未找到，请刷新页面重试', 'error'); return; }
    var countEl = document.getElementById('gx-export-selected-count');
    if (countEl) countEl.textContent = gxGetSelectedIds().length;
    var status = document.getElementById('gx-export-status');
    if (status) status.textContent = '';
    modal.style.display = 'flex';
}

function closeExportModal(e) {
    if (e && e.target !== e.currentTarget) return;
    var modal = document.getElementById('gx-export-modal');
    if (modal) modal.style.display = 'none';
}

function confirmExport() {
    var assets = Array.prototype.map.call(
        document.querySelectorAll('input.gx-export-asset:checked'),
        function(cb) { return cb.value; }
    );
    var dirEl = document.getElementById('gx-export-dir');
    var scopeEl = document.querySelector('input[name="gx-export-scope"]:checked');
    var status = document.getElementById('gx-export-status');

    if (assets.length === 0) { showToast('请至少勾选一项导出资产', 'error'); return; }
    if (!dirEl || !dirEl.value.trim()) { showToast('请填写目标目录', 'error'); return; }
    var output_dir = dirEl.value.trim();
    var scope = scopeEl ? scopeEl.value : 'all';

    var vidIds = [];
    if (scope === 'selected') {
        vidIds = gxGetSelectedIds();
        if (vidIds.length === 0) {
            showToast('未勾选任何视频，请先在数据表勾选或改为全部导出', 'error');
            return;
        }
    }

    if (status) { status.textContent = '正在导出...'; status.style.color = 'var(--text2)'; }

    guaxiaoApi('/api/guaxiao/export_assets', {
        method: 'POST',
        body: {vid_ids: vidIds, assets: assets, output_dir: output_dir}
    }).then(function(r) {
        if (r.success) {
            var ac = r.asset_counts || {};
            var parts = assets.map(function(a) { return a + ': ' + (ac[a] || 0); });
            var msg = '导出完成：共 ' + (r.total || 0) + ' 个视频，成功 ' + (r.succeeded || 0) + '，失败 ' + (r.failed || 0) + '，跳过 ' + (r.skipped || 0) + '；资产：' + parts.join('、');
            if (status) { status.textContent = msg; status.style.color = (r.failed || 0) > 0 ? '#e67e22' : 'var(--accent)'; }
            showToast(msg, (r.failed || 0) > 0 ? 'error' : 'success');
        } else {
            if (status) { status.textContent = '导出失败: ' + (r.error || '未知'); status.style.color = '#c0392b'; }
            showToast(r.error || '导出失败', 'error');
        }
    }).catch(function(e) {
        if (status) { status.textContent = '请求异常: ' + (e.message || ''); status.style.color = '#c0392b'; }
        showToast(e.message || '请求异常', 'error');
    });
}
