/* share_list_inline.js - 从 share_list.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 98 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

function formatSize(size) {
    if (!size && size !== 0) return '-';
    if (size < 1024) return size + ' B';
    if (size < 1024 * 1024) return (size / 1024).toFixed(1) + ' KB';
    if (size < 1024 * 1024 * 1024) return (size / 1024 / 1024).toFixed(1) + ' MB';
    return (size / 1024 / 1024 / 1024).toFixed(2) + ' GB';
}

function formatTime(ts) {
    if (!ts) return '-';
    try {
        var d = new Date(ts * 1000);
        return d.getFullYear() + '-' +
            String(d.getMonth() + 1).padStart(2, '0') + '-' +
            String(d.getDate()).padStart(2, '0') + ' ' +
            String(d.getHours()).padStart(2, '0') + ':' +
            String(d.getMinutes()).padStart(2, '0');
    } catch (e) { return '-'; }
}

function escapeHtml(str) {
    if (str == null) return '';
    return String(str).replace(/[&<>"']/g, function(ch) {
        return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
}

function loadShares() {
    var tbody = document.getElementById('share-list-body');
    fetch('/api/share/list')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (!data.success) {
                tbody.innerHTML = '<tr><td colspan="6" class="empty-cell"><img src="/icons/ic_error.svg" alt="" class="icon-sm"> 加载失败: ' + escapeHtml(data.error || '') + '</td></tr>';
                return;
            }
            var shares = data.shares || [];
            if (shares.length === 0) {
                tbody.innerHTML = '<tr><td colspan="6" class="empty-cell"><img src="/icons/ic_link.svg" alt="" class="icon-sm"> 还没有创建任何分享链接</td></tr>';
                return;
            }
            var html = '';
            shares.forEach(function(s) {
                var shareUrl = window.location.origin + '/share/' + s.token;
                html += '<tr>' +
                    '<td title="' + escapeHtml(s.file_name) + '">' + escapeHtml(s.file_name) + '</td>' +
                    '<td class="cell-muted">' + formatTime(s.created_at) + '</td>' +
                    '<td class="cell-muted">' + formatTime(s.expires_at) + '</td>' +
                    '<td class="cell-muted">' + (s.download_count || 0) + '</td>' +
                    '<td class="cell-muted" title="' + escapeHtml(shareUrl) + '">' + escapeHtml(shareUrl) + '</td>' +
                    '<td><div class="share-actions">' +
                        '<button class="share-action-btn copy" onclick="copyLink(\'' + escapeHtml(shareUrl) + '\')"><img src="/icons/ic_clipboard.svg" alt="" class="icon-sm"> 复制</button>' +
                        '<button class="share-action-btn delete" onclick="deleteShare(\'' + s.token + '\')"><img src="/icons/ic_delete.svg" alt="" class="icon-sm"> 删除</button>' +
                    '</div></td>' +
                    '</tr>';
            });
            tbody.innerHTML = html;
        })
        .catch(function(e) {
            tbody.innerHTML = '<tr><td colspan="6" class="empty-cell"><img src="/icons/ic_warning.svg" alt="" class="icon-sm"> 网络错误: ' + escapeHtml(e.message) + '</td></tr>';
        });
}

function copyLink(url) {
    if (navigator.clipboard) {
        navigator.clipboard.writeText(url).then(function() {
            showAlert('链接已复制到剪贴板！');
        }).catch(function() {
            uiCopyPanel('请复制链接', url);
        });
    } else {
        uiCopyPanel('请复制链接', url);
    }
}

function deleteShare(token) {
    showConfirm('确认删除此分享链接？删除后无法恢复。', function() {
        fetch('/api/share/delete', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ token: token })
        })
            .then(function(r) { return r.json(); })
            .then(function(data) {
                if (data.success) {
                    showAlert('分享链接已删除');
                    loadShares();
                } else {
                    showAlert('删除失败: ' + (data.error || ''));
                }
            })
            .catch(function(e) {
                showAlert('网络错误: ' + e.message);
            });
    }, '确认删除');
}

loadShares();
