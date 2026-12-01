let currentDir = '';

async function loadFiles(dir = '') {
    currentDir = dir;
    const q = document.getElementById('search-input')?.value || '';
    const sort = document.getElementById('sort-select')?.value || 'name';
    const order = document.getElementById('order-select')?.value || 'asc';
    const url = `/api/file/search?dir=${encodeURIComponent(dir)}&q=${encodeURIComponent(q)}&sort=${sort}&order=${order}`;
    const res = await fetch(url);
    const files = await res.json();
    renderFiles(files);
}

function renderFiles(files) {
    const container = document.getElementById('file-list');
    if (!container) return;
    container.innerHTML = '';

    if (window.innerWidth < 768) {
        renderMobileList(files, container);
    } else {
        renderDesktopTable(files, container);
    }
}

function renderDesktopTable(files, container) {
    const table = document.createElement('table');
    table.className = 'file-table';
    table.innerHTML = `
        <thead>
            <tr>
                <th>名称</th>
                <th>大小</th>
                <th>修改日期</th>
                <th>操作</th>
            </tr>
        </thead>
        <tbody></tbody>
    `;
    const tbody = table.querySelector('tbody');
    files.forEach(f => {
        const tr = document.createElement('tr');
        const fullPath = currentDir ? `${currentDir}/${f.name}` : f.name;
        const icon = f.type === 'dir' ? '<img src="/icons/ic_folder.svg" alt="" class="icon-sm">' : getFileIcon(f.name);
        tr.innerHTML = `
            <td style="cursor:pointer" onclick="${f.type === 'dir' ? `loadFiles('${fullPath}')` : `previewOrDownload('${fullPath}', '${f.name}')`}">
                ${icon} ${f.name}
            </td>
            <td>${f.type === 'dir' ? '-' : formatSize(f.size)}</td>
            <td>${new Date(f.modified * 1000).toLocaleDateString()}</td>
            <td>
                ${f.type === 'file' ? `<button class="btn" onclick="downloadFile('${fullPath}')">下载</button>` : ''}
            </td>
        `;
        tbody.appendChild(tr);
    });
    container.appendChild(table);
}

function renderMobileList(files, container) {
    const list = document.createElement('ul');
    list.className = 'file-list-mobile';
    files.forEach(f => {
        const li = document.createElement('li');
        li.className = 'file-list-item';
        const fullPath = currentDir ? `${currentDir}/${f.name}` : f.name;
        const icon = f.type === 'dir' ? '<img src="/icons/ic_folder.svg" alt="" class="icon-sm">' : getFileIcon(f.name);
        li.innerHTML = `
            <div class="file-icon">${icon}</div>
            <div class="file-details" onclick="${f.type === 'dir' ? `loadFiles('${fullPath}')` : `previewOrDownload('${fullPath}', '${f.name}')`}">
                <div class="file-name">${f.name}</div>
                <div class="file-meta">
                    <span>${f.type === 'dir' ? '文件夹' : formatSize(f.size)}</span>
                    <span>${new Date(f.modified * 1000).toLocaleDateString()}</span>
                </div>
            </div>
            <div class="file-actions">
                ${f.type === 'file' ? `<button class="btn" onclick="event.stopPropagation();downloadFile('${fullPath}')">下载</button>` : ''}
            </div>
        `;
        list.appendChild(li);
    });
    container.appendChild(list);
}

function getFileIcon(name) {
    const ext = name.split('.').pop().toLowerCase();
    if (['jpg','jpeg','png','gif','bmp'].includes(ext)) return '<img src="/icons/ic_image.svg" alt="" class="icon-sm">';
    if (['mp4','mkv','avi','mov','flv','wmv'].includes(ext)) return '<img src="/icons/ic_video.svg" alt="" class="icon-sm">';
    if (['mp3','wav','flac'].includes(ext)) return '<img src="/icons/ic_music.svg" alt="" class="icon-sm">';
    return '<img src="/icons/ic_file.svg" alt="" class="icon-sm">';
}

function previewOrDownload(relativePath, filename) {
    const ext = filename.split('.').pop().toLowerCase();
    if (['jpg','jpeg','png','gif','bmp'].includes(ext)) {
        window.open(`/api/gallery/image?path=${encodeURIComponent(relativePath)}`);
    } else if (['mp4','mkv','avi','mov'].includes(ext)) {
        window.open(`/player?video=${encodeURIComponent(relativePath)}`);
    } else {
        window.open(`/api/file/download?path=${encodeURIComponent(relativePath)}`);
    }
}

function downloadFile(relativePath) {
    window.open(`/api/file/download?path=${encodeURIComponent(relativePath)}`);
}

function uploadFile() {
    const input = document.createElement('input');
    input.type = 'file';
    input.onchange = async (e) => {
        const file = e.target.files[0];
        if (!file) return;
        const formData = new FormData();
        formData.append('file', file);
        formData.append('dir', currentDir);
        await fetch('/api/file/upload', {method:'POST', body:formData});
        loadFiles(currentDir);
    };
    input.click();
}

function formatSize(bytes) {
    if (bytes < 1024) return bytes + ' B';
    else if (bytes < 1048576) return (bytes/1024).toFixed(1) + ' KB';
    else if (bytes < 1073741824) return (bytes/1048576).toFixed(1) + ' MB';
    else return (bytes/1073741824).toFixed(1) + ' GB';
}

// 响应式处理：监听窗口变化，重新渲染当前目录
let resizeTimer;
window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
        if (currentDir !== undefined) loadFiles(currentDir);
    }, 300);
});

// 搜索排序联动
function debounce(fn, delay) {
    let timer;
    return (...args) => {
        clearTimeout(timer);
        timer = setTimeout(() => fn(...args), delay);
    };
}

window.addEventListener('DOMContentLoaded', () => {
    if (document.getElementById('file-list')) {
        loadFiles('');
        document.getElementById('search-input')?.addEventListener('input', debounce(loadFiles, 300));
        document.getElementById('sort-select')?.addEventListener('change', loadFiles);
        document.getElementById('order-select')?.addEventListener('change', loadFiles);
    }
});

// ===== 文件管理器快捷键 =====
(function() {
    if (window.shortcutManager) {
        shortcutManager.setContext('file');

        shortcutManager.register('file', 'space', function() {
            const selectedRow = document.querySelector('.file-table tbody tr:hover') || 
                                document.querySelector('.file-table tbody tr:first-child');
            if (selectedRow) {
                selectedRow.click();
            }
        }, '预览文件');

        shortcutManager.register('file', 'delete', function() {
            const selectedRow = document.querySelector('.file-table tbody tr:hover');
            if (selectedRow) {
                const td = selectedRow.querySelector('td:first-child');
                if (td) {
                    const name = td.textContent.trim();
                    const fullPath = currentDir ? `${currentDir}/${name}` : name;
                    showConfirm(`确定要删除 "${name}" 吗？`, function() {
                        fetch(`/api/file/delete?path=${encodeURIComponent(fullPath)}`, {
                            method: 'DELETE'
                        }).then(function() {
                            loadFiles(currentDir);
                        }).catch(function() {
                            showAlert('删除失败');
                        });
                    }, '确认删除');
                }
            }
        }, '删除文件');

        shortcutManager.register('file', 'backspace', function() {
            shortcutManager.executeHandler('file', 'delete');
        }, '删除文件');

        shortcutManager.register('file', 'ctrl+c', function() {
            const selectedRow = document.querySelector('.file-table tbody tr:hover');
            if (selectedRow) {
                const td = selectedRow.querySelector('td:first-child');
                if (td) {
                    const name = td.textContent.trim();
                    const fullPath = currentDir ? `${currentDir}/${name}` : name;
                    localStorage.setItem('pycloud_copy_path', fullPath);
                    localStorage.setItem('pycloud_copy_type', 'copy');
                    showAlert('已复制', '提示');
                }
            }
        }, '复制');

        shortcutManager.register('file', 'ctrl+x', function() {
            const selectedRow = document.querySelector('.file-table tbody tr:hover');
            if (selectedRow) {
                const td = selectedRow.querySelector('td:first-child');
                if (td) {
                    const name = td.textContent.trim();
                    const fullPath = currentDir ? `${currentDir}/${name}` : name;
                    localStorage.setItem('pycloud_copy_path', fullPath);
                    localStorage.setItem('pycloud_copy_type', 'cut');
                    showAlert('已剪切', '提示');
                }
            }
        }, '剪切');

        shortcutManager.register('file', 'ctrl+v', function() {
            const copyPath = localStorage.getItem('pycloud_copy_path');
            const copyType = localStorage.getItem('pycloud_copy_type');
            if (copyPath && copyType) {
                fetch('/api/file/move', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        source: copyPath,
                        destination: currentDir || '/',
                        type: copyType
                    })
                }).then(function(r) {
                    if (r.ok) {
                        loadFiles(currentDir);
                        if (copyType === 'cut') {
                            localStorage.removeItem('pycloud_copy_path');
                            localStorage.removeItem('pycloud_copy_type');
                        }
                    }
                }).catch(function() {
                    showAlert('粘贴失败');
                });
            }
        }, '粘贴');

        shortcutManager.register('file', 'ctrl+n', function() {
            showPrompt('请输入文件夹名称', function(name) {
                if (name && name.trim()) {
                    const fullPath = currentDir ? `${currentDir}/${name.trim()}` : name.trim();
                    fetch(`/api/file/mkdir?path=${encodeURIComponent(fullPath)}`, {
                        method: 'POST'
                    }).then(function() {
                        loadFiles(currentDir);
                    }).catch(function() {
                        showAlert('创建失败');
                    });
                }
            }, '', '文件夹名称', '新建文件夹');
        }, '新建文件夹');

        shortcutManager.register('file', 'enter', function() {
            const selectedRow = document.querySelector('.file-table tbody tr:hover') || 
                                document.querySelector('.file-table tbody tr:first-child');
            if (selectedRow) {
                selectedRow.click();
            }
        }, '打开文件/文件夹');
    }
})();