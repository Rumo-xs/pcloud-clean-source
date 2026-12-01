/* share_verify_inline.js - 从 share_verify.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 85 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

        var token = window.location.pathname.replace(/^\/share\/?/, '').replace(/\/$/, '');
        var fileInfo = null;

        function formatSize(size) {
            if (!size && size !== 0) return '-';
            if (size < 1024) return size + ' B';
            if (size < 1024 * 1024) return (size / 1024).toFixed(1) + ' KB';
            if (size < 1024 * 1024 * 1024) return (size / 1024 / 1024).toFixed(1) + ' MB';
            return (size / 1024 / 1024 / 1024).toFixed(2) + ' GB';
        }

        function loadFileInfo() {
            fetch('/api/share/info/' + encodeURIComponent(token))
                .then(function(r) { return r.json(); })
                .then(function(data) {
                    if (data.error) {
                        document.getElementById('file-name').textContent = data.error;
                        document.getElementById('verify-btn').style.display = 'none';
                        document.getElementById('password-input').style.display = 'none';
                        return;
                    }
                    fileInfo = data.share;
                    document.getElementById('file-name').textContent = fileInfo.file_name;
                    document.getElementById('file-meta').textContent = '文件大小: ' + formatSize(fileInfo.file_size);
                    if (!fileInfo.has_password) {
                        document.getElementById('password-input').style.display = 'none';
                        document.getElementById('verify-btn').style.display = 'none';
                        showDownloadLink();
                    }
                })
                .catch(function(e) {
                    document.getElementById('file-name').textContent = '加载失败';
                    console.error(e);
                });
        }

        function showDownloadLink() {
            document.getElementById('password-input').style.display = 'none';
            document.getElementById('verify-btn').style.display = 'none';
            var downloadArea = document.getElementById('download-area');
            downloadArea.style.display = 'block';
            document.getElementById('download-link').href = '/api/share/download/' + encodeURIComponent(token);
        }

        function verifyPassword() {
            var pw = document.getElementById('password-input').value;
            var btn = document.getElementById('verify-btn');
            var err = document.getElementById('verify-error');
            if (!pw) {
                err.textContent = '请输入分享密码';
                err.style.display = 'block';
                return;
            }
            btn.disabled = true;
            btn.textContent = '验证中...';
            err.style.display = 'none';
            fetch('/api/share/verify/' + encodeURIComponent(token), {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ password: pw })
            })
                .then(function(r) { return r.json(); })
                .then(function(data) {
                    if (data.success && data.verified) {
                        showDownloadLink();
                    } else {
                        err.textContent = '密码错误，请重试';
                        err.style.display = 'block';
                        btn.disabled = false;
                        btn.textContent = '验证密码';
                    }
                })
                .catch(function(e) {
                    err.textContent = '网络错误: ' + e.message;
                    err.style.display = 'block';
                    btn.disabled = false;
                    btn.textContent = '验证密码';
                });
        }

        document.getElementById('password-input').addEventListener('keydown', function(e) {
            if (e.key === 'Enter') verifyPassword();
        });

        loadFileInfo();
    
