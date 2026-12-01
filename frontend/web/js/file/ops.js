/* file/ops.js - 文件操作 + 拖放 + 右键菜单 + 安全 + 压缩解压
 * 拆分自原 file_inline.js (2026-08-18)
 * 职责：拖放、右键菜单、删除/重命名/新建、安全状态、复制/移动、对比、压缩/解压、归档任务面板
 * 加载顺序：第 4 个加载
 */

function handleDragStart(e, panel, path) {
    e.dataTransfer.effectAllowed = 'copyMove';
    draggedData = {
        panel: panel,
        path: path
    };
    e.target.classList.add('dragging');
}

function handleDragEnd(e) {
    e.target.classList.remove('dragging');
    document.querySelectorAll('.fm-panel.drag-over').forEach(el => el.classList.remove('drag-over'));
    document.querySelectorAll('.fm-file-area.drag-over').forEach(el => el.classList.remove('drag-over'));
    draggedData = null;
}

function handleDragEnter(e, panel) {
    if (!draggedData || draggedData.panel === panel) return;
    e.preventDefault();
    e.stopPropagation();
    document.getElementById('fm-panel-' + panel).classList.add('drag-over');
    document.getElementById('file-area-' + panel).classList.add('drag-over');
}

function handleDragOver(e, panel) {
    if (!draggedData || draggedData.panel === panel) return;
    e.preventDefault();
    e.stopPropagation();
    e.dataTransfer.dropEffect = e.ctrlKey || e.metaKey ? 'copy' : 'move';
}

function handleDragLeave(e, panel) {
    e.preventDefault();
    e.stopPropagation();
    const panelEl = document.getElementById('fm-panel-' + panel);
    const fileArea = document.getElementById('file-area-' + panel);
    const rect = fileArea.getBoundingClientRect();
    if (e.clientX <= rect.left || e.clientX >= rect.right || e.clientY <= rect.top || e.clientY >= rect.bottom) {
        panelEl.classList.remove('drag-over');
        fileArea.classList.remove('drag-over');
    }
}

function handleDrop(e, targetPanel) {    e.preventDefault();
    e.stopPropagation();
    
    document.getElementById('fm-panel-' + targetPanel).classList.remove('drag-over');
    document.getElementById('file-area-' + targetPanel).classList.remove('drag-over');
    
    if (!draggedData || draggedData.panel === targetPanel) return;
    
    const isCopy = e.ctrlKey || e.metaKey;
    const sourcePath = draggedData.path;
    const targetDir = panels[targetPanel].currentDir;
    
    if (isCopy) {
        performCopy([sourcePath], targetDir);
    } else {
        performMove([sourcePath], targetDir);
    }
}

/* ===== 拖放到文件夹（支持同面板内拖进子目录、跨面板拖到目标文件夹） =====
 * 面板级 drop 只处理"拖到另一面板的空白区"；拖到某个文件夹图标上时必须
 * 由文件夹自己接手，否则同面板内整理目录（把文件拖进旁边的子文件夹）完全不可用。
 */
function handleFolderDragOver(e) {
    if (!draggedData) return;
    e.preventDefault();
    e.stopPropagation();
    const el = e.currentTarget;
    if (el) {
        el.style.outline = '2px solid var(--accent, #5865f2)';
        el.style.outlineOffset = '-2px';
    }
    e.dataTransfer.dropEffect = (e.ctrlKey || e.metaKey) ? 'copy' : 'move';
}

function handleFolderDragLeave(e) {
    const el = e.currentTarget;
    if (el) {
        el.style.outline = '';
        el.style.outlineOffset = '';
    }
}

function handleDropOnFolder(e, panel, dirPath) {
    e.preventDefault();
    e.stopPropagation();
    const el = e.currentTarget;
    if (el) {
        el.style.outline = '';
        el.style.outlineOffset = '';
        el.classList.remove('drag-over');
    }
    if (!draggedData) return;
    const src = draggedData.path;
    if (!src || src === dirPath) return;
    // 目录拖进自己的子目录会形成自包含，必须先拦（后端也会拦，但这里提示更直接）
    if (String(dirPath).indexOf(String(src) + '/') === 0) {
        alert('不能把文件夹移动到它自己的子目录里');
        return;
    }
    const isCopy = e.ctrlKey || e.metaKey;
    if (isCopy) {
        performCopy([src], dirPath);
    } else {
        performMove([src], dirPath);
    }
}

function showContextMenu(e, panel, path) {
    e.preventDefault();
    activePanel = panel;
    const p = panels[panel];
    
    if (!p.selectedFiles.has(path)) {
        p.selectedFiles.clear();
        p.selectedFiles.add(path);
        updateSelectionUI();
        renderFiles(panel);
    }
    
    const menu = document.getElementById('context-menu');
    const secInfo = document.getElementById('ctx-security-info');
    const secDetail = document.getElementById('ctx-security-detail');
    const rescanBtn = document.getElementById('ctx-rescan-btn');
    const cached = panels[panel].securityCache[path];

    if (cached && cached.status) {
        secInfo.style.display = 'block';
        let detailHtml = '状态：' + getSecurityStatusText(cached.status);
        if (cached.threat_name) detailHtml += '<br>威胁：' + escapeHtml(cached.threat_name);
        if (cached.scan_time) detailHtml += '<br>扫描时间：' + formatTime(cached.scan_time);
        secDetail.innerHTML = detailHtml;
        rescanBtn.style.display = 'flex';
    } else {
        secInfo.style.display = 'none';
        rescanBtn.style.display = 'none';
    }

    // Vue 化后：显隐与定位委托给 file.html 内联 Vue 实例（FileVueApi），保留原生兜底
    if (window.FileVueApi && window.FileVueApi.showMenu) {
        window.FileVueApi.showMenu(e.clientX, e.clientY);
        setTimeout(() => {
            const rect = menu.getBoundingClientRect();
            if (rect.right > window.innerWidth) {
                window.FileVueApi.showMenu(window.innerWidth - rect.width - 10, e.clientY);
            }
            if (rect.bottom > window.innerHeight) {
                window.FileVueApi.showMenu(e.clientX, window.innerHeight - rect.height - 10);
            }
        }, 0);
    } else {
        menu.style.left = e.clientX + 'px';
        menu.style.top = e.clientY + 'px';
        menu.classList.add('show');

        setTimeout(() => {
            const rect = menu.getBoundingClientRect();
            if (rect.right > window.innerWidth) {
                menu.style.left = (window.innerWidth - rect.width - 10) + 'px';
            }
            if (rect.bottom > window.innerHeight) {
                menu.style.top = (window.innerHeight - rect.height - 10) + 'px';
            }
        }, 0);
    }
}

function hideContextMenu() {
    if (window.FileVueApi && window.FileVueApi.hideMenu) {
        window.FileVueApi.hideMenu();
        return;
    }
    document.getElementById('context-menu').classList.remove('show');
}

function deleteSelected() {
    const p = panels[activePanel];
    if (p.selectedFiles.size === 0) return;
    const paths = Array.from(p.selectedFiles);
    const msg = paths.length === 1 
        ? `确认删除【${paths[0].split('/').pop()}】？`
        : `确认删除选中的 ${paths.length} 项？此操作不可恢复。`;
    
    if (!confirm(msg)) return;
    
    Promise.all(paths.map(path => {
        return fetch('/api/file/delete', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ path: path })
        });
    })).then(() => {
        loadFiles(p.currentDir, activePanel);
    });
}

async function renameSelected() {
    const p = panels[activePanel];
    if (p.selectedFiles.size !== 1) return;
    const path = Array.from(p.selectedFiles)[0];
    const oldName = path.split('/').pop();
    // 原 prompt 在 Electron 壳里不弹窗且返回 null → 点了没反应
    const newName = await uiPrompt({ title: '重命名', defaultValue: oldName });

    if (!newName || newName.trim() === oldName) return;
    
    const newPath = path.substring(0, path.length - oldName.length) + newName.trim();
    
    fetch('/api/file/batch/rename', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ items: [{ from: path, to: newPath }] })
    }).then(r => r.json()).then(data => {
        if (data.success) {
            loadFiles(p.currentDir, activePanel);
        } else {
            alert('重命名失败：' + (data.error || '未知错误'));
        }
    });
}

async function openMkdirDialog() {
    const p = panels[activePanel];
    const name = await uiPrompt({ title: '新建文件夹', defaultValue: '新建文件夹' });
    if (!name || !name.trim()) return;
    
    fetch('/api/file/mkdir', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ dir: p.currentDir, name: name.trim() })
    }).then(r => r.json()).then(data => {
        if (data.success) {
            loadFiles(p.currentDir, activePanel);
        } else {
            alert('创建失败：' + (data.error || '未知错误'));
        }
    });
}

function getSecurityStatusText(status) {
    const map = {
        'safe': '安全',
        'dangerous': '威胁',
        'pending': '待扫描',
        'scanning': '扫描中',
        'manually_approved': '已放行'
    };
    return map[status] || status;
}

function getSecurityIconHtml(status, threatName) {
    const iconMap = {
        'safe': '<i class="fas fa-shield-alt safe" title="安全"></i>',
        'manually_approved': '<i class="fas fa-shield-alt manually_approved" title="已放行"></i>',
        'dangerous': '<i class="fas fa-exclamation-triangle dangerous" title="威胁：' + escapeHtml(threatName || '未知') + '"></i>',
        'pending': '<i class="fas fa-clock pending" title="待扫描"></i>',
        'scanning': '<i class="fas fa-clock scanning" title="扫描中"></i>'
    };
    return iconMap[status] || '';
}

function fetchSecurityStatus(files, panel) {
    const fileItems = files.filter(f => f.type !== 'dir');
    if (fileItems.length === 0) return;
    fileItems.forEach(file => {
        fetch('/api/security/status?path=' + encodeURIComponent(file.path))
            .then(r => r.json())
            .then(data => {
                if (data.status) {
                    panels[panel].securityCache[file.path] = data;
                    updateSecurityUI(file.path, panel, data.status, data.threat_name);
                }
            })
            .catch(() => {});
    });
}

function updateSecurityUI(path, panel, status, threatName) {
    const iconHtml = getSecurityIconHtml(status, threatName);
    const gridItems = document.querySelectorAll(`#file-grid-${panel} .fm-grid-item`);
    gridItems.forEach(item => {
        if (item.dataset.path !== path) return;
        const nameEl = item.querySelector('.fm-grid-name');
        if (nameEl) {
            const iconSpan = nameEl.querySelector('.fm-security-icon');
            if (iconSpan) iconSpan.innerHTML = iconHtml;
        }
        if (status === 'dangerous') item.classList.add('dangerous-file');
        else item.classList.remove('dangerous-file');
    });

    const listItems = document.querySelectorAll(`#file-list-${panel} .fm-list-item`);
    listItems.forEach(item => {
        if (item.dataset.path !== path) return;
        const nameEl = item.querySelector('.fm-list-name');
        if (nameEl) {
            const iconSpan = nameEl.querySelector('.fm-security-icon');
            if (iconSpan) iconSpan.innerHTML = iconHtml;
            if (status === 'dangerous') {
                item.classList.add('dangerous-file');
                let badge = nameEl.querySelector('.fm-threat-badge');
                if (!badge) {
                    badge = document.createElement('span');
                    badge.className = 'fm-threat-badge';
                    nameEl.appendChild(badge);
                }
                badge.textContent = '威胁：' + (threatName || '未知');
                badge.style.display = 'inline-flex';
            } else {
                item.classList.remove('dangerous-file');
                const badge = nameEl.querySelector('.fm-threat-badge');
                if (badge) badge.style.display = 'none';
            }
        }
    });
}

function showSecurityWarning(name, onConfirm) {
    showConfirm('该文件被安全系统标记为威胁，是否仍要访问？', onConfirm, '安全警告 - ' + name);
}

function rescanSelected() {
    const p = panels[activePanel];
    if (p.selectedFiles.size !== 1) return;
    const path = Array.from(p.selectedFiles)[0];
    fetch('/api/security/scan', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ path: path })
    }).then(r => r.json()).then(data => {
        if (data.success) {
            delete p.securityCache[path];
            setTimeout(() => fetchSecurityStatus([{path: path, type: 'file'}], activePanel), 500);
        } else {
            alert('重新扫描失败：' + (data.error || '未知错误'));
        }
    }).catch(() => alert('重新扫描请求失败'));
}

/* ===================== 回收站 =====================
 * 后端接口（均已就绪）：/api/file/trash/{list,restore,permanent_delete,clear,size}
 * 交互：列表 + 单项恢复/彻底删除 + 清空；删除项在回收站保留 30 天后由后端自动清理。
 */
let _trashItems = [];

function _trashEl() { return document.getElementById('trash-modal'); }

function closeTrash() {
    const el = _trashEl();
    if (el) el.remove();
}

function openTrash() {
    if (_trashEl()) return;                    // 已打开：幂等
    const mask = document.createElement('div');
    mask.id = 'trash-modal';
    mask.style.cssText = 'position:fixed;inset:0;z-index:10000;display:flex;align-items:center;'
        + 'justify-content:center;background:rgba(0,0,0,.55);backdrop-filter:blur(2px)';
    mask.innerHTML = ''
        + '<div style="width:min(680px,92vw);max-height:80vh;display:flex;flex-direction:column;'
        + 'background:var(--bg-card,#161b22);border:1px solid var(--border,#252a34);border-radius:14px;'
        + 'box-shadow:0 24px 60px rgba(0,0,0,.5);overflow:hidden">'
        +   '<div style="display:flex;align-items:center;gap:10px;padding:14px 16px;border-bottom:1px solid var(--border,#252a34)">'
        +     '<img src="/icons/fm_trash.svg" alt="" style="width:18px;height:18px;opacity:.85">'
        +     '<div style="flex:1;min-width:0">'
        +       '<div style="font-size:15px;font-weight:600;color:var(--text,#f0f4ff)">回收站</div>'
        +       '<div id="trash-sub" style="font-size:12px;color:var(--text3,#8a98b5);margin-top:2px">加载中…</div>'
        +     '</div>'
        +     '<button type="button" data-trash-act="close" title="关闭" '
        +       'style="width:28px;height:28px;border:0;border-radius:8px;background:transparent;'
        +       'color:var(--text2,#8a98b5);font-size:18px;line-height:1;cursor:pointer">×</button>'
        +   '</div>'
        +   '<div id="trash-body" style="flex:1;overflow-y:auto;padding:8px 10px 10px"></div>'
        +   '<div style="display:flex;align-items:center;gap:10px;padding:12px 16px;border-top:1px solid var(--border,#252a34)">'
        +     '<button type="button" data-trash-act="clear" '
        +       'style="padding:7px 14px;border:1px solid rgba(239,68,68,.45);border-radius:8px;'
        +       'background:transparent;color:#ef4444;font-size:13px;cursor:pointer">清空回收站</button>'
        +     '<span style="flex:1"></span>'
        +     '<button type="button" data-trash-act="close" '
        +       'style="padding:7px 16px;border:1px solid var(--border,#252a34);border-radius:8px;'
        +       'background:var(--bg3,#0d1117);color:var(--text,#f0f4ff);font-size:13px;cursor:pointer">关闭</button>'
        +   '</div>'
        + '</div>';
    document.body.appendChild(mask);

    mask.addEventListener('mousedown', function (e) {
        if (e.target === mask) closeTrash();      // 点遮罩关闭
    });
    // 事件委托：文件名里可能带引号，绝不把它拼进 onclick
    mask.addEventListener('click', function (e) {
        const btn = e.target.closest('[data-trash-act]');
        if (!btn) return;
        const act = btn.getAttribute('data-trash-act');
        const id = btn.getAttribute('data-trash-id') || '';
        if (act === 'close') closeTrash();
        else if (act === 'restore') trashRestore(id);
        else if (act === 'delete') trashDeletePermanently(id, btn.getAttribute('data-trash-name') || '');
        else if (act === 'clear') trashClearAll();
    });
    document.addEventListener('keydown', _trashEsc);
    loadTrashList();
}

function _trashEsc(e) {
    if (e.key === 'Escape' && _trashEl()) {
        closeTrash();
        document.removeEventListener('keydown', _trashEsc);
    }
}

function _trashMsg(html) {
    const body = document.getElementById('trash-body');
    if (body) body.innerHTML = '<div style="padding:32px 16px;text-align:center;font-size:13px;'
        + 'color:var(--text3,#8a98b5)">' + html + '</div>';
}

async function loadTrashList() {
    _trashMsg('加载中…');
    try {
        const r = await fetch('/api/file/trash/list', { credentials: 'same-origin' });
        const d = await r.json();
        if (!d.success) throw new Error(d.error || '列表加载失败');
        _trashItems = d.items || [];
        const total = _trashItems.reduce(function (s, it) { return s + (it.size || 0); }, 0);
        const sub = document.getElementById('trash-sub');
        if (sub) sub.textContent = _trashItems.length + ' 项 · ' + formatSize(total);
        // 回收站是全局目录：普通用户只拿到自己删的条目，「清空」是管理员专属
        const clearBtn = document.querySelector('[data-trash-act="clear"]');
        if (clearBtn) clearBtn.style.display = d.managed ? '' : 'none';
        renderTrashList();
    } catch (e) {
        _trashMsg('加载失败：' + escapeHtml(String(e.message || e)));
    }
}

function renderTrashList() {
    const body = document.getElementById('trash-body');
    if (!body) return;
    if (!_trashItems.length) {
        _trashMsg('空');
        return;
    }
    const rowStyle = 'display:flex;align-items:center;gap:10px;padding:10px 8px;border-radius:10px';
    const btnStyle = 'padding:5px 10px;border-radius:7px;font-size:12px;cursor:pointer;border:1px solid var(--border,#252a34);background:transparent';
    let html = '';
    for (let i = 0; i < _trashItems.length; i++) {
        const it = _trashItems[i];
        const name = escapeHtml(it.filename || (it.original_path || '').split('/').pop() || '未命名');
        const orig = escapeHtml(it.original_path || '');
        const when = escapeHtml(it.deleted_at || '');
        const size = formatSize(it.size || 0);
        const id = escapeHtml(it.trash_id || '');
        html += '<div style="' + rowStyle + '" '
            + 'onmouseover="this.style.background=\'var(--bg3,#0d1117)\'" '
            + 'onmouseout="this.style.background=\'transparent\'">'
            +   '<div style="flex:1;min-width:0">'
            +     '<div style="font-size:13px;color:var(--text,#f0f4ff);white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="' + name + '">' + name + '</div>'
            +     '<div style="font-size:11px;color:var(--text3,#8a98b5);margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis" title="' + orig + '">原位置：' + orig + '</div>'
            +   '</div>'
            +   '<div style="font-size:11px;color:var(--text3,#8a98b5);text-align:right;white-space:nowrap">'
            +     when + '<br>' + size
            +   '</div>'
            +   '<div style="display:flex;gap:6px;flex-shrink:0">'
            +     '<button type="button" data-trash-act="restore" data-trash-id="' + id + '" '
            +       'style="' + btnStyle + ';color:var(--accent,#4f9dff)">恢复</button>'
            +     '<button type="button" data-trash-act="delete" data-trash-id="' + id + '" '
            +       'data-trash-name="' + name + '" '
            +       'style="' + btnStyle + ';color:#ef4444;border-color:rgba(239,68,68,.4)">删除</button>'
            +   '</div>'
            + '</div>';
    }
    body.innerHTML = html;
}

async function trashRestore(id) {
    if (!id) return;
    try {
        const r = await fetch('/api/file/trash/restore', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ trash_id: id })
        });
        const d = await r.json();
        if (!d.success) throw new Error(d.error || '恢复失败');
        await loadTrashList();
        if (typeof loadFiles === 'function') loadFiles(panels[activePanel].currentDir, activePanel);
    } catch (e) {
        alert('恢复失败：' + (e.message || e));
    }
}

async function trashDeletePermanently(id, name) {
    if (!id) return;
    if (!confirm('彻底删除【' + (name || '该项') + '】？\n\n此操作不可恢复，文件将从磁盘移除。')) return;
    try {
        const r = await fetch('/api/file/trash/permanent_delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ trash_id: id })
        });
        const d = await r.json();
        if (!d.success) throw new Error(d.error || '删除失败');
        await loadTrashList();
    } catch (e) {
        alert('删除失败：' + (e.message || e));
    }
}

async function trashClearAll() {
    if (!_trashItems.length) { alert('回收站已经是空的'); return; }
    if (!confirm('清空回收站？将永久删除全部 ' + _trashItems.length + ' 项，此操作不可恢复。')) return;
    try {
        const r = await fetch('/api/file/trash/clear', { method: 'POST' });
        const d = await r.json();
        if (!d.success) throw new Error(d.error || '清空失败');
        await loadTrashList();
    } catch (e) {
        alert('清空失败：' + (e.message || e));
    }
}

/* ============ 移动 / 复制（跨根目录 + 元数据跟随 + 进度） ============
 * 后端为异步任务：POST /api/file/move|copy → 202 + job_id，
 * 再轮询 /api/file/op/status 直到 done/error。
 * 跨盘搬几 GB 视频时物理搬运要几十秒，同步请求会挂死前端，必须走任务。
 */

var _FM_OP_LABEL = { move: '移动', copy: '复制' };

function performMove(paths, targetDir) {
    _fmAskAndRun('move', paths, targetDir);
}

function performCopy(paths, targetDir) {
    _fmAskAndRun('copy', paths, targetDir);
}

function _fmAskAndRun(kind, paths, targetDir) {
    if (!paths || paths.length === 0) return;
    // 多根时 currentDir='' 表示"根目录列表"，不是某个目录 —— 拖到那里无法确定目标
    if (!targetDir && Object.keys(fmRoots || {}).length > 1) {
        alert('目标栏当前停在根目录列表，请先进入某个根目录再操作');
        return;
    }
    const label = _FM_OP_LABEL[kind] || '移动';
    const first = String(paths[0]).split('/').pop();
    const destShow = fmDirLabel(targetDir);
    // 同名冲突 / 元数据跟随是用户最关心的两点，提前说清楚
    const msg = paths.length === 1
        ? `确认${label}【${first}】到【${destShow}】？\n\n该文件关联的刮削信息、播放进度、收藏与播放列表会一并${label}。`
        : `确认${label}选中的 ${paths.length} 项到【${destShow}】？\n\n关联的刮削信息、播放进度、收藏会一并${label}。`;
    if (!confirm(msg)) return;
    _fmStartOp(kind, paths, targetDir);
}

function _fmStartOp(kind, paths, targetDir) {
    const label = _FM_OP_LABEL[kind] || '移动';
    _fmProgress(label + '中…', 0, '正在提交任务');
    fetch('/api/file/' + kind, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ paths: paths, dest: targetDir || '' })
    }).then(function (r) {
        return r.json().then(function (d) { return { ok: r.ok, status: r.status, data: d }; });
    }).then(function (res) {
        if (!res.ok || !res.data.job_id) {
            _fmProgress(label + '失败', 0, res.data.error || ('HTTP ' + res.status), true);
            setTimeout(function () { _fmHideProgress(true); }, 6000);
            return;
        }
        _fmPollOp(res.data.job_id, kind, res.data.total || paths.length);
    }).catch(function (e) {
        _fmProgress(label + '失败', 0, '网络错误：' + e.message, true);
        setTimeout(function () { _fmHideProgress(true); }, 6000);
    });
}

function _fmPollOp(jobId, kind, total) {
    const label = _FM_OP_LABEL[kind] || '移动';
    fetch('/api/file/op/status?job=' + encodeURIComponent(jobId))
        .then(function (r) { return r.json(); })
        .then(function (job) {
            if (job.error && !job.status) {
                _fmProgress(label + '失败', 0, job.error, true);
                setTimeout(function () { _fmHideProgress(true); }, 6000);
                return;
            }
            const t = job.total || total || 1;
            const done = job.done || 0;
            const pct = Math.max(2, Math.min(99, Math.round(done / t * 100)));
            if (job.status === 'running') {
                const cur = job.current ? String(job.current).split('/').pop() : '';
                _fmProgress(`${label}中… ${done}/${t}`, pct, cur ? ('正在处理：' + cur) : '准备中…');
                setTimeout(function () { _fmPollOp(jobId, kind, total); }, 400);
                return;
            }
            _fmFinishOp(job, kind);
        })
        .catch(function () {
            setTimeout(function () { _fmPollOp(jobId, kind, total); }, 800);
        });
}

function _fmFinishOp(job, kind) {
    const label = _FM_OP_LABEL[kind] || '移动';
    const moved = job.moved || 0;
    const failed = job.failed || 0;
    let detail = '';
    if (failed > 0) {
        detail = (job.errors || []).slice(0, 5).map(function (e) {
            return '· ' + String(e.path || '').split('/').pop() + '：' + (e.error || '失败');
        }).join('\n');
        if ((job.errors || []).length > 5) detail += '\n… 其余 ' + (job.errors.length - 5) + ' 条见日志';
    }
    if (job.status === 'error') {
        _fmProgress(label + '失败', 0, job.error || '任务异常', true);
    } else if (failed === 0) {
        _fmProgress(label + '完成', 100, `成功 ${moved} 项（元数据已同步）`);
    } else {
        _fmProgress(`${label}完成：成功 ${moved}，失败 ${failed}`, 100, detail, true);
    }
    // 两栏都可能受影响（跨面板移动时源/目标各在一栏）
    loadFiles(panels[activePanel].currentDir, activePanel);
    if (panelMode === 'double') {
        const other = activePanel === 'left' ? 'right' : 'left';
        loadFiles(panels[other].currentDir, other);
    }
    setTimeout(function () { _fmHideProgress(failed > 0); }, failed > 0 ? 12000 : 3500);
}

function _fmEnsureOpBox() {
    let box = document.getElementById('fm-op-box');
    if (box) return box;
    box = document.createElement('div');
    box.id = 'fm-op-box';
    box.style.cssText = 'position:fixed;right:20px;bottom:56px;z-index:99999;min-width:280px;max-width:420px;'
        + 'padding:12px 14px;border-radius:10px;background:var(--bg2,#1c1f26);border:1px solid var(--border,#333);'
        + 'color:var(--text,#eee);font-size:13px;box-shadow:0 8px 28px rgba(0,0,0,.45);display:none;';
    box.innerHTML = ''
        + '<div id="fm-op-title" style="font-weight:600;margin-bottom:8px;"></div>'
        + '<div style="height:6px;background:var(--glass,rgba(255,255,255,.08));border-radius:3px;overflow:hidden;">'
        + '<div id="fm-op-bar" style="height:100%;width:0;background:var(--accent,#5865f2);transition:width .25s;"></div></div>'
        + '<div id="fm-op-detail" style="margin-top:8px;color:var(--text3,#9aa0a6);font-size:12px;'
        + 'white-space:pre-wrap;max-height:150px;overflow:auto;"></div>'
        + '<div style="margin-top:8px;text-align:right;">'
        + '<button id="fm-op-close" onclick="_fmHideProgress(false)" style="display:none;padding:3px 10px;'
        + 'background:var(--glass,rgba(255,255,255,.08));border:1px solid var(--border,#333);border-radius:6px;'
        + 'color:var(--text2,#aaa);cursor:pointer;font-size:12px;">关闭</button></div>';
    document.body.appendChild(box);
    return box;
}

function _fmProgress(title, pct, detail, isError) {
    const box = _fmEnsureOpBox();
    box.style.display = 'block';
    const t = document.getElementById('fm-op-title');
    const bar = document.getElementById('fm-op-bar');
    const det = document.getElementById('fm-op-detail');
    t.textContent = title;
    t.style.color = isError ? 'var(--danger,#f85149)' : 'var(--text,#eee)';
    bar.style.width = Math.max(0, Math.min(100, pct || 0)) + '%';
    bar.style.background = isError ? 'var(--danger,#f85149)' : 'var(--accent,#5865f2)';
    det.textContent = detail || '';
    document.getElementById('fm-op-close').style.display = isError ? 'inline-block' : 'none';
}

function _fmHideProgress(keepVisible) {
    const box = document.getElementById('fm-op-box');
    if (!box) return;
    if (keepVisible) return;      // 有失败明细时保留，等用户手动关
    box.style.display = 'none';
}

function _fmPickDirAndRun(kind) {
    const p = panels[activePanel];
    if (p.selectedFiles.size === 0) return;
    if (typeof FileSelector === 'undefined') {
        alert('目录选择器未加载，请刷新页面后重试');
        return;
    }
    const paths = Array.from(p.selectedFiles);
    FileSelector.open({
        title: (kind === 'copy' ? '复制到…' : '移动到…') + '（可跨根目录）',
        root: '',
        mode: 'dir',
        multiple: false,
        confirmText: '选此目录',
        onConfirm: function (dirs) {
            const d = dirs && dirs[0];
            if (!d || !d.path) return;
            _fmAskAndRun(kind, paths, d.path);
        }
    });
}

function copySelected() {
    const p = panels[activePanel];
    if (p.selectedFiles.size === 0) return;
    if (panelMode === 'double') {
        const targetPanel = activePanel === 'left' ? 'right' : 'left';
        performCopy(Array.from(p.selectedFiles), panels[targetPanel].currentDir);
    } else {
        _fmPickDirAndRun('copy');
    }
}

function moveSelected() {
    const p = panels[activePanel];
    if (p.selectedFiles.size === 0) return;
    if (panelMode === 'double') {
        const targetPanel = activePanel === 'left' ? 'right' : 'left';
        performMove(Array.from(p.selectedFiles), panels[targetPanel].currentDir);
    } else {
        _fmPickDirAndRun('move');
    }
}

function compareSelected() {
    const p = panels[activePanel];
    if (p.selectedFiles.size !== 1) return;
    
    const otherPanel = activePanel === 'left' ? 'right' : 'left';
    const op = panels[otherPanel];
    
    if (op.selectedFiles.size !== 1) {
        alert('请在另一面板也选择一个文件进行对比');
        return;
    }
    
    const path1 = Array.from(p.selectedFiles)[0];
    const path2 = Array.from(op.selectedFiles)[0];
    
    alert(`文件对比功能开发中\n\n左栏文件：${path1}\n右栏文件：${path2}`);
}

function openExtractDialog() {
    const p = panels[activePanel];
    const selected = Array.from(p.selectedFiles);
    if (selected.length === 0) return;

    const listEl = document.getElementById('extract-file-list');
    listEl.innerHTML = selected.map(name =>
        `<div class="archive-file-item"><img src="/icons/ic_package.svg" alt="" class="icon-sm"> ${escapeHtml(name)}</div>`
    ).join('');

    document.getElementById('extract-password').value = '';
    document.getElementById('extract-target').value = 'same';
    document.getElementById('extract-custom-path-group').style.display = 'none';
    document.getElementById('extract-show-password').checked = false;

    document.getElementById('extract-modal').style.display = 'flex';
}

function closeExtractDialog(e) {
    if (e && e.target !== e.currentTarget && e.type === 'click') return;
    document.getElementById('extract-modal').style.display = 'none';
}

function toggleExtractPassword() {
    const input = document.getElementById('extract-password');
    const chk = document.getElementById('extract-show-password');
    input.type = chk.checked ? 'text' : 'password';
}

document.addEventListener('DOMContentLoaded', function() {
    const targetSel = document.getElementById('extract-target');
    if (targetSel) {
        targetSel.addEventListener('change', function() {
            document.getElementById('extract-custom-path-group').style.display =
                this.value === 'custom' ? 'flex' : 'none';
        });
    }
});

function submitExtract() {
    const p = panels[activePanel];
    const selected = Array.from(p.selectedFiles);
    if (selected.length === 0) return;

    const targetMode = document.getElementById('extract-target').value;
    const password = document.getElementById('extract-password').value;
    const customPath = document.getElementById('extract-custom-path').value;

    const btn = document.getElementById('extract-submit-btn');
    btn.disabled = true;
    btn.textContent = '处理中...';

    const sources = selected.map(name =>
        p.currentDir ? p.currentDir + '/' + name : name
    );

    let target = '';
    if (targetMode === 'here') {
        target = p.currentDir;
    } else if (targetMode === 'custom') {
        target = p.currentDir ? p.currentDir + '/' + customPath : customPath;
    }

    const apiEndpoint = sources.length > 1 ? '/api/file/archive/batch_extract' : '/api/file/archive/extract';
    const payload = sources.length > 1
        ? { sources, target, password, same_dir: targetMode !== 'custom' && targetMode !== 'here' }
        : { source: sources[0], target, password };

    if (targetMode === 'same') {
        delete payload.target;
        payload.same_dir = true;
    }

    fetch(apiEndpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    }).then(r => r.json()).then(function(data) {
        btn.disabled = false;
        btn.textContent = '开始解压';
        closeExtractDialog();
        
        if (data.error) {
            alert('解压失败: ' + data.error);
            return;
        }
        
        showArchivePanel();
        startArchivePolling();
        loadArchiveTasks();
    }).catch(function(err) {
        btn.disabled = false;
        btn.textContent = '开始解压';
        alert('请求失败: ' + err);
    });
}

function openCompressDialog() {
    const p = panels[activePanel];
    const selected = Array.from(p.selectedFiles);
    if (selected.length === 0) return;

    const listEl = document.getElementById('compress-file-list');
    listEl.innerHTML = selected.map(name =>
        `<div class="archive-file-item"><img src="/icons/ic_folder.svg" alt="" class="icon-sm"> ${escapeHtml(name)}</div>`
    ).join('');

    let defaultName = selected.length === 1
        ? selected[0].replace(/\.[^.]+$/, '')
        : 'archive';
    
    document.getElementById('compress-filename').value = defaultName + '.zip';
    document.getElementById('compress-password').value = '';
    document.getElementById('compress-format').value = 'zip';
    document.getElementById('compress-level').value = 5;
    document.getElementById('compress-level-value').textContent = '5';
    document.getElementById('compress-show-password').checked = false;
    document.getElementById('compress-encrypt-filenames').checked = false;

    document.getElementById('compress-modal').style.display = 'flex';
}

function closeCompressDialog(e) {
    if (e && e.target !== e.currentTarget && e.type === 'click') return;
    document.getElementById('compress-modal').style.display = 'none';
}

function toggleCompressPassword() {
    const input = document.getElementById('compress-password');
    const chk = document.getElementById('compress-show-password');
    input.type = chk.checked ? 'text' : 'password';
}

function updateCompressLevel() {
    const val = document.getElementById('compress-level').value;
    document.getElementById('compress-level-value').textContent = val;
}

document.addEventListener('DOMContentLoaded', function() {
    const fmtSel = document.getElementById('compress-format');
    if (fmtSel) {
        fmtSel.addEventListener('change', function() {
            const nameInput = document.getElementById('compress-filename');
            const name = nameInput.value.replace(/\.[^.]+$/, '');
            const extMap = {
                'zip': '.zip',
                '7z': '.7z',
                'tar': '.tar',
                'gzip': '.tar.gz',
                'bzip2': '.tar.bz2'
            };
            nameInput.value = name + (extMap[this.value] || '.zip');
        });
    }
});

function submitCompress() {
    const p = panels[activePanel];
    const selected = Array.from(p.selectedFiles);
    if (selected.length === 0) return;

    const format = document.getElementById('compress-format').value;
    const filename = document.getElementById('compress-filename').value;
    const password = document.getElementById('compress-password').value;
    const compression_level = parseInt(document.getElementById('compress-level').value);
    const encrypt_filenames = document.getElementById('compress-encrypt-filenames').checked;

    if (!filename) {
        alert('请输入压缩文件名');
        return;
    }

    const btn = document.getElementById('compress-submit-btn');
    btn.disabled = true;
    btn.textContent = '处理中...';

    const sources = selected.map(name =>
        p.currentDir ? p.currentDir + '/' + name : name
    );

    const target = p.currentDir ? p.currentDir + '/' + filename : filename;

    fetch('/api/file/archive/create', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            sources,
            target,
            password,
            format,
            compression_level,
            encrypt_filenames
        })
    }).then(r => r.json()).then(function(data) {
        btn.disabled = false;
        btn.textContent = '开始压缩';
        closeCompressDialog();
        
        if (data.error) {
            alert('压缩失败: ' + data.error);
            return;
        }
        
        showArchivePanel();
        startArchivePolling();
        loadArchiveTasks();
    }).catch(function(err) {
        btn.disabled = false;
        btn.textContent = '开始压缩';
        alert('请求失败: ' + err);
    });
}

function showArchivePanel() {
    document.getElementById('archive-task-panel').style.display = 'flex';
    archivePanelVisible = true;
}

function hideArchivePanel() {
    document.getElementById('archive-task-panel').style.display = 'none';
    archivePanelVisible = false;
}

function toggleArchivePanel() {
    const body = document.querySelector('#archive-task-panel .archive-task-body');
    if (body.style.display === 'none') {
        body.style.display = 'block';
    } else {
        body.style.display = 'none';
    }
}

function startArchivePolling() {
    if (_archivePollTimer) return;
    _archivePollTimer = setInterval(loadArchiveTasks, 2000);
}

function loadArchiveTasks() {
    fetch('/api/file/archive/tasks')
        .then(r => r.json())
        .then(function(tasks) {
            archiveTasks = tasks || [];
            renderArchiveTasks();
        }).catch(() => {});
}

function renderArchiveTasks() {
    const listEl = document.getElementById('archive-task-list');
    const countEl = document.getElementById('archive-task-count');
    
    const runningCount = archiveTasks.filter(t => t.status === 'running' || t.status === 'pending').length;
    countEl.textContent = archiveTasks.length;
    
    if (archiveTasks.length === 0) {
        listEl.innerHTML = '<div class="archive-task-empty">暂无任务</div>';
        return;
    }

    listEl.innerHTML = archiveTasks.map(task => {
        const sourceName = task.source ? task.source.split(/[\\/]/).pop() : '未知';
        const typeText = task.task_type === 'extract' ? '解压' : '压缩';
        const progress = task.progress || 0;
        
        let statusText = '等待中';
        let statusClass = 'stopped';
        if (task.status === 'running') {
            statusText = '进行中';
            statusClass = 'running';
        } else if (task.status === 'completed') {
            statusText = '已完成';
            statusClass = 'completed';
        } else if (task.status === 'error') {
            statusText = '失败';
            statusClass = 'error';
        } else if (task.status === 'stopped') {
            statusText = '已停止';
            statusClass = 'stopped';
        }

        let actions = '';
        if (task.status === 'running' || task.status === 'pending') {
            actions += `<button class="archive-task-action-btn" onclick="stopArchiveTask('${task.id}')">停止</button>`;
        }
        actions += `<button class="archive-task-action-btn danger" onclick="removeArchiveTask('${task.id}')">删除</button>`;

        return `
            <div class="archive-task-item" id="archive-task-${task.id}">
                <div class="archive-task-item-header">
                    <div class="archive-task-name">[${typeText}] ${escapeHtml(sourceName)}</div>
                    <span class="archive-task-status ${statusClass}">${statusText}</span>
                </div>
                <div class="archive-task-progress">
                    <div class="archive-task-progress-bar ${statusClass === 'error' ? 'error' : ''}" style="width:${progress}%"></div>
                </div>
                <div class="archive-task-info">
                    <span>${progress.toFixed(1)}%</span>
                    <span>${task.current_file ? escapeHtml(task.current_file.split(/[\\/]/).pop()) : ''}</span>
                </div>
                ${task.error ? `<div style="font-size:11px;color:var(--fm-danger);margin-top:4px;">${escapeHtml(task.error)}</div>` : ''}
                <div class="archive-task-actions">${actions}</div>
            </div>`;
    }).join('');
}

function stopArchiveTask(taskId) {
    fetch('/api/file/archive/task/' + taskId + '/stop', { method: 'POST' })
        .then(r => r.json())
        .then(() => loadArchiveTasks())
        .catch(err => alert('停止失败: ' + err));
}

function removeArchiveTask(taskId) {
    if (!confirm('确定删除此任务？')) return;
    fetch('/api/file/archive/task/' + taskId, { method: 'DELETE' })
        .then(r => r.json())
        .then(() => loadArchiveTasks())
        .catch(err => alert('删除失败: ' + err));
}
