/* file/download.js - 下载管理面板 + 入口初始化
 * 拆分自原 file_inline.js (2026-08-18)
 * 职责：下载任务面板（添加/暂停/恢复/取消/删除/通知）、全局初始化（事件绑定、首次加载）
 * 加载顺序：第 5 个加载（最后）
 */

function startDownloadAutoRefresh() {
    stopDownloadAutoRefresh();
    downloadRefreshTimer = setInterval(function() {
        if (!downloadPanelVisible) return;
        loadDownloadTasks();
    }, 2000);
}

function stopDownloadAutoRefresh() {
    if (downloadRefreshTimer) {
        clearInterval(downloadRefreshTimer);
        downloadRefreshTimer = null;
    }
}

function toggleDownloadPanel() {
    const panel = document.getElementById('download-panel');
    downloadPanelVisible = !downloadPanelVisible;
    
    if (downloadPanelVisible) {
        panel.classList.add('show');
        loadDownloadTasks();
        startDownloadAutoRefresh();
        loadDownloadSavePaths();
    } else {
        panel.classList.remove('show');
        stopDownloadAutoRefresh();
    }
}

function loadDownloadTasks() {
    fetch('/api/file/download/list')
        .then(r => r.json())
        .then(function(data) {
            if (data.success && Array.isArray(data.tasks)) {
                downloadTasks = data.tasks;
                renderDownloadList();
                updateDownloadBadge();
            }
        })
        .catch(function(){});
}

function updateDownloadBadge() {
    const active = downloadTasks.filter(t => t.status === 'downloading' || t.status === 'pending').length;
    const badge = document.getElementById('download-badge');
    const count = document.getElementById('download-count');
    
    if (active > 0) {
        badge.style.display = 'inline';
        badge.textContent = active;
    } else {
        badge.style.display = 'none';
    }
    
    count.textContent = downloadTasks.length;
}

function renderDownloadList() {
    const listEl = document.getElementById('download-list');
    
    if (downloadTasks.length === 0) {
        listEl.innerHTML = `
            <div class="download-empty">
                <div class="download-empty-icon"><img src="/icons/ic_download.svg" alt=""></div>
                <div class="download-empty-text">暂无下载任务</div>
            </div>`;
        return;
    }
    
    listEl.innerHTML = downloadTasks.map(task => {
        const statusText = {
            pending: '排队中',
            downloading: '下载中',
            paused: '已暂停',
            completed: '<img src="/icons/ic_check2.svg" alt="" class="icon-sm"> 完成',
            failed: '<img src="/icons/ic_close.svg" alt="" class="icon-sm"> 失败',
            cancelled: '已取消'
        }[task.status] || task.status;
        
        const progress = task.progress || 0;
        const sizeInfo = task.total_size > 0 
            ? `${formatSize(task.downloaded_size || 0)} / ${formatSize(task.total_size)}`
            : formatSize(task.downloaded_size || 0);
        
        const speed = task.speed || 0;
        const speedInfo = speed > 0 ? `${formatSize(speed)}/s` : '';
        
        let actions = '';
        if (task.status === 'downloading') {
            actions = `<button class="download-action-btn" onclick="pauseDownload('${task.id}')">暂停</button>`;
        } else if (task.status === 'paused') {
            actions = `<button class="download-action-btn" onclick="resumeDownload('${task.id}')">恢复</button>`;
        } else if (task.status === 'pending') {
            actions = `<button class="download-action-btn" onclick="cancelDownload('${task.id}')">取消</button>`;
        }
        
        if (task.status === 'completed' || task.status === 'failed' || task.status === 'cancelled') {
            actions += `<button class="download-action-btn danger" onclick="removeDownload('${task.id}')">删除</button>`;
        }
        
        return `
            <div class="download-item" data-status="${task.status}" id="download-item-${task.id}">
                <div class="download-item-icon">${getIcon(task.filename || 'file', 'file')}</div>
                <div class="download-item-name">${escapeHtml(task.filename || '未知文件')}</div>
                <div class="download-item-info">
                    <span>${sizeInfo}</span>
                    ${speedInfo ? `<span>· ${speedInfo}</span>` : ''}
                </div>
                <div class="download-item-status">
                    <span class="download-status-badge" data-status="${task.status}">${statusText}</span>
                    <span style="font-size:11px;color:var(--fm-text3);">${progress.toFixed(1)}%</span>
                </div>
                <div class="download-item-bar">
                    <span class="download-item-fill" style="width:${progress}%"></span>
                </div>
                <div class="download-item-actions">${actions}</div>
            </div>`;
    }).join('');
}

function loadDownloadSavePaths() {
    fetch('/api/file/paths')
        .then(r => r.json())
        .then(function(paths) {
            const select = document.getElementById('download-save-path');
            select.innerHTML = '';
            
            const allPaths = [];
            paths.forEach((p, i) => {
                allPaths.push({ value: p.path, label: p.display || p.path });
            });
            
            if (panels.left.currentDir) {
                const currentAbs = panels.left.currentDir.startsWith('@') 
                    ? panels.left.currentDir 
                    : paths[0]?.path && panels.left.currentDir 
                        ? paths[0].path + (panels.left.currentDir.startsWith('/') ? '' : '/') + panels.left.currentDir
                        : panels.left.currentDir;
                allPaths.unshift({ 
                    value: currentAbs, 
                    label: '📍 当前目录 - ' + (panels.left.currentDir || '根目录') 
                });
            }
            
            allPaths.forEach(p => {
                const option = document.createElement('option');
                option.value = p.value;
                option.textContent = p.label;
                select.appendChild(option);
            });
        })
        .catch(function(){});
}

function openAddDownloadModal() {
    document.getElementById('download-url').value = '';
    document.getElementById('download-filename').value = '';
    loadDownloadSavePaths();
    document.getElementById('download-add-modal').classList.add('show');
}

function closeAddDownloadModal() {
    document.getElementById('download-add-modal').classList.remove('show');
}

function submitAddDownload() {
    const url = document.getElementById('download-url').value.trim();
    const savePath = document.getElementById('download-save-path').value;
    const filename = document.getElementById('download-filename').value.trim();
    
    if (!url) {
        alert('请输入下载链接');
        return;
    }
    if (!savePath) {
        alert('请选择保存路径');
        return;
    }
    
    const submitBtn = document.querySelector('.download-add-submit');
    submitBtn.disabled = true;
    submitBtn.textContent = '添加中...';
    
    fetch('/api/file/download/add', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ url, save_path: savePath, filename: filename || undefined })
    }).then(r => r.json()).then(function(data) {
        if (data.success) {
            closeAddDownloadModal();
            loadDownloadTasks();
            if (!downloadPanelVisible) {
                toggleDownloadPanel();
            }
        } else {
            alert('添加失败：' + (data.error || '未知错误'));
        }
        submitBtn.disabled = false;
        submitBtn.textContent = '添加';
    }).catch(function() {
        alert('添加失败，请检查网络');
        submitBtn.disabled = false;
        submitBtn.textContent = '添加';
    });
}

function pauseDownload(taskId) {
    fetch('/api/file/download/pause', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ task_id: taskId })
    }).then(r => r.json()).then(function(data) {
        if (data.success) {
            loadDownloadTasks();
        }
    });
}

function resumeDownload(taskId) {
    fetch('/api/file/download/resume', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ task_id: taskId })
    }).then(r => r.json()).then(function(data) {
        if (data.success) {
            loadDownloadTasks();
        }
    });
}

function cancelDownload(taskId) {
    if (!confirm('确认取消此下载任务？')) return;
    
    fetch('/api/file/download/cancel', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ task_id: taskId })
    }).then(r => r.json()).then(function(data) {
        if (data.success) {
            loadDownloadTasks();
        }
    });
}

function removeDownload(taskId) {
    if (!confirm('确认删除此下载任务记录？')) return;
    
    fetch('/api/file/download/remove', {
        method: 'DELETE',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ task_id: taskId })
    }).then(r => r.json()).then(function(data) {
        if (data.success) {
            loadDownloadTasks();
        }
    });
}

setInterval(function() {
    if (!downloadPanelVisible) return;
    
    downloadTasks.forEach(task => {
        if (task.status === 'completed' && !task._notified) {
            task._notified = true;
            if (window.notificationManager) {
                window.notificationManager.sendDownloadComplete(task.filename);
            }
        }
    });
}, 3000);

/* ========== 全局初始化（依赖前面所有模块已加载完成） ========== */
document.addEventListener('click', hideContextMenu);
document.addEventListener('keydown', function(e) {
    const target = e.target;
    if (target && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName))) {
        return;
    }
    if (e.key === 'Delete') {
        e.preventDefault();
        deleteSelected();
    } else if (e.key === 'F2') {
        e.preventDefault();
        renameSelected();
    } else if (e.key === 'Escape') {
        hideContextMenu();
        const uploadModal = document.getElementById('upload-progress-modal');
        if (uploadModal.style.display === 'flex') closeUploadModal();
    } else if ((e.altKey && e.key === 'ArrowUp') || e.key === 'Backspace') {
        const p = panels[activePanel];
        if (p.parentDir) {
            e.preventDefault();
            navigateTo(p.parentDir, activePanel);
        }
    }
});

const savedView = localStorage.getItem('fm-view');
if (savedView) setView(savedView);

loadFmRoots();   // 根目录名（多根时面包屑显示真实盘名而不是 @0）
loadFiles('', 'left');
startFileAutoRefresh();
