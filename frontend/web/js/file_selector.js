/**
 * 统一文件选择组件
 * 提供「路径输入 + 文件浏览」双模式，支持 PC / 手机端 / 设置页共用
 *
 * 用法（文件模式，默认）：
 *   FileSelector.open({
 *       title: '选择视频文件',           // 弹窗标题
 *       root: '/videos',                // 文件浏览根目录
 *       mode: 'file',                   // 'file'(默认) | 'dir'(仅目录选择)
 *       extensions: ['mp4','mkv','avi','mov','flv','wmv','webm','ts','m4v'],
 *       multiple: true,                 // 是否多选
 *       onConfirm: function(files) {    // 确认回调，files = [{path, name, size}]
 *           console.log('选中文件:', files);
 *       }
 *   });
 *
 * 用法（目录模式）：
 *   FileSelector.open({
 *       title: '选择扫描目录',
 *       root: '',
 *       mode: 'dir',                    // 仅显示目录，隐藏文件
 *       multiple: false,
 *       confirmText: '扫描此目录',       // 确认按钮文字（可选）
 *       onConfirm: function(dirs) {     // dirs = [{path, name}]
 *           console.log('选中目录:', dirs);
 *       }
 *   });
 */
var FileSelector = (function() {

    var _overlay = null;
    var _opts = {};
    var _selectedPaths = {};
    var _currentDir = '';

    function _ensureDom() {
        if (_overlay) return;
        _overlay = document.createElement('div');
        _overlay.className = 'file-selector-overlay';
        _overlay.style.cssText = 'display:none;position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,0.6);z-index:99998;align-items:center;justify-content:center;';
        _overlay.innerHTML = ''
            + '<div class="file-selector-box" style="background:var(--bg1,#1a1a2e);border:1px solid var(--border,#333);border-radius:12px;width:90%;max-width:600px;max-height:80vh;display:flex;flex-direction:column;">'
            + '  <div class="file-selector-header" style="display:flex;justify-content:space-between;align-items:center;padding:16px 20px;border-bottom:1px solid var(--border,#333);">'
            + '    <span class="file-selector-title" style="font-size:16px;font-weight:600;color:var(--text,#eee);">选择文件</span>'
            + '    <button class="file-selector-close" onclick="FileSelector.close()" style="background:none;border:none;color:var(--text3,#888);font-size:22px;cursor:pointer;">&times;</button>'
            + '  </div>'
            + '  <div style="padding:12px 20px;border-bottom:1px solid var(--border,#333);">'
            + '    <div style="display:flex;gap:8px;">'
            + '      <input type="text" id="fs_path_input" placeholder="直接输入文件路径，多个用逗号分隔" style="flex:1;padding:8px 12px;background:var(--glass,rgba(255,255,255,0.05));border:1px solid var(--border,#333);border-radius:8px;color:var(--text,#eee);font-size:13px;" onkeydown="if(event.key===\'Enter\')FileSelector._addManual()">'
            + '      <button class="btn btn-sm btn-secondary" onclick="FileSelector._addManual()" style="padding:8px 14px;"><img src="/icons/ic_plus.svg" alt="" class="icon-sm"> 添加</button>'
            + '    </div>'
            + '    <div style="margin-top:8px;display:flex;gap:8px;align-items:center;">'
            + '      <button class="btn btn-sm" onclick="FileSelector._toggleBrowser()" id="fs_browse_btn" style="padding:6px 12px;background:var(--glass,rgba(255,255,255,0.05));border:1px solid var(--border,#333);border-radius:6px;color:var(--text,#eee);cursor:pointer;"><img src="/icons/ic_folder.svg" alt="" class="icon-sm"> 浏览文件</button>'
            + '      <span id="fs_selected_count" style="font-size:12px;color:var(--text3,#888);">已选 0 个</span>'
            + '    </div>'
            + '  </div>'
            + '  <div id="fs_browser" style="display:none;flex:1;overflow-y:auto;padding:8px 20px;min-height:200px;">'
            + '    <div id="fs_breadcrumb" style="font-size:12px;color:var(--text3,#888);margin-bottom:8px;word-break:break-all;"></div>'
            + '    <div id="fs_file_list" style="display:flex;flex-direction:column;gap:4px;"></div>'
            + '  </div>'
            + '  <div id="fs_selected_list" style="max-height:120px;overflow-y:auto;padding:8px 20px;border-top:1px solid var(--border,#333);">'
            + '    <div id="fs_chips" style="display:flex;flex-wrap:wrap;gap:4px;"></div>'
            + '  </div>'
            + '  <div class="file-selector-footer" style="display:flex;justify-content:flex-end;gap:8px;padding:16px 20px;border-top:1px solid var(--border,#333);">'
            + '    <button class="btn btn-secondary" onclick="FileSelector.close()" style="padding:8px 20px;">取消</button>'
            + '    <button class="btn btn-primary" onclick="FileSelector._confirm()" style="padding:8px 20px;"><img src="/icons/ic_check.svg" alt="" class="icon-sm"> 确认选择</button>'
            + '  </div>'
            + '</div>';
        document.body.appendChild(_overlay);
        _overlay.addEventListener('click', function(e) {
            if (e.target === _overlay) close();
        });
    }

    function open(opts) {
        _opts = opts || {};
        _selectedPaths = {};
        _ensureDom();
        _overlay.querySelector('.file-selector-title').textContent = _opts.title || '选择文件';
        // 重置状态
        _overlay.querySelector('#fs_path_input').value = '';
        _overlay.querySelector('#fs_browser').style.display = 'none';
        _overlay.querySelector('#fs_browse_btn').innerHTML = '<img src="/icons/ic_folder.svg" alt="" class="icon-sm"> 浏览文件';
        _currentDir = _opts.root || '';
        _renderChips();
        _renderCount();
        // 目录模式下隐藏路径输入区与已选清单区，调整确认按钮文字
        var isDirMode = _opts.mode === 'dir';
        var pathInputWrap = _overlay.querySelector('#fs_path_input').parentElement.parentElement;
        pathInputWrap.style.display = isDirMode ? 'none' : 'block';
        _overlay.querySelector('#fs_selected_list').style.display = isDirMode ? 'none' : 'block';
        var confirmBtn = _overlay.querySelector('.file-selector-footer .btn-primary');
        if (confirmBtn) {
            confirmBtn.innerHTML = '<img src="/icons/ic_check.svg" alt="" class="icon-sm"> ' + (_opts.confirmText || (isDirMode ? '选择此目录' : '确认选择'));
        }
        _overlay.style.display = 'flex';
        // 如果有 root 或目录模式，自动展开浏览
        if (_opts.root || isDirMode) {
            _toggleBrowser();
        }
    }

    function close() {
        if (_overlay) _overlay.style.display = 'none';
    }

    function _addManual() {
        var input = _overlay.querySelector('#fs_path_input');
        var val = input.value.trim();
        if (!val) return;
        var paths = val.split(/[,;，；\n]/).map(function(p){return p.trim();}).filter(Boolean);
        paths.forEach(function(p) {
            if (!_selectedPaths[p]) {
                _selectedPaths[p] = { path: p, name: p.split('/').pop(), size: 0 };
            }
        });
        input.value = '';
        _renderChips();
        _renderCount();
    }

    function _toggleBrowser() {
        var browser = _overlay.querySelector('#fs_browser');
        var btn = _overlay.querySelector('#fs_browse_btn');
        if (browser.style.display === 'none') {
            browser.style.display = 'block';
            btn.innerHTML = '<img src="/icons/ic_folder.svg" alt="" class="icon-sm"> 收起浏览';
            _loadDir(_currentDir);
        } else {
            browser.style.display = 'none';
            btn.innerHTML = '<img src="/icons/ic_folder.svg" alt="" class="icon-sm"> 浏览文件';
        }
    }

    function _loadDir(dir) {
        _currentDir = dir || '';
        var listEl = _overlay.querySelector('#fs_file_list');
        var breadcrumbEl = _overlay.querySelector('#fs_breadcrumb');
        listEl.innerHTML = '<div style="color:var(--text3,#888);padding:12px;">加载中...</div>';
        // 目录模式下显示当前目录路径作为标题
        if (_opts.mode === 'dir') {
            breadcrumbEl.innerHTML = '当前目录: <span style="color:var(--text,#eee);">' + (_currentDir || '/') + '</span>'
                + ' <button onclick="FileSelector._selectCurrentDir()" style="margin-left:8px;padding:2px 10px;background:var(--accent,#5865f2);border:none;border-radius:4px;color:#fff;cursor:pointer;font-size:11px;">选择此目录</button>';
        } else {
            breadcrumbEl.textContent = '当前: ' + (_currentDir || '/');
        }

        var url = '/api/file/list?dir=' + encodeURIComponent(_currentDir);
        fetch(url)
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (data.error) {
                listEl.innerHTML = '<div style="color:var(--danger,#f85149);padding:12px;">' + data.error + '</div>';
                return;
            }
            // 兼容多种返回格式：data 可以是数组、或 {items:[]}/{files:[]}
            var items = [];
            if (Array.isArray(data)) {
                items = data;
            } else {
                items = data.items || data.files || data.list || [];
            }
            var html = '';
            var isDirMode = _opts.mode === 'dir';

            // 返回上级（dir 模式下也显示）
            if (_currentDir && _currentDir !== '/' && _currentDir !== _opts.root) {
                html += '<div class="fs-item" onclick="FileSelector._goUp()" style="padding:8px 12px;cursor:pointer;border-radius:6px;display:flex;align-items:center;gap:8px;color:var(--text2,#aaa);">'
                      + '  <span><img src="/icons/ic_folder.svg" alt="" class="icon-sm"></span><span>.. 上级目录</span>'
                      + '</div>';
            }

            var exts = _opts.extensions || [];
            var extSet = {};
            exts.forEach(function(e){ extSet[e.toLowerCase()] = true; });

            // 目录模式下按名称排序
            if (isDirMode) {
                items.sort(function(a, b) {
                    var na = a.name || a.filename || '';
                    var nb = b.name || b.filename || '';
                    return na.localeCompare(nb, 'zh');
                });
            }

            items.forEach(function(item) {
                var name = item.name || item.filename || '';
                var isDir = item.is_dir || item.isdir || item.type === 'dir' || item.type === 'directory';
                var path = item.path || (_currentDir ? _currentDir + '/' + name : name);
                var size = item.size || 0;

                if (isDir) {
                    if (isDirMode) {
                        // 目录模式：显示选中状态 + 进入按钮
                        var selected = _selectedPaths[path] ? '<img src="/icons/ic_check.svg" alt="" class="icon-sm"> ' : '⬜ ';
                        var bg = _selectedPaths[path] ? 'background:rgba(var(--accent-rgb,88,101,242),0.15);' : '';
                        var safePath = path.replace(/'/g, "\\'");
                        var safeName = name.replace(/'/g, "\\'");
                        html += '<div class="fs-item" style="padding:8px 12px;border-radius:6px;display:flex;align-items:center;gap:8px;color:var(--text,#eee);' + bg + '" onmouseover="this.style.background=\'var(--glass,rgba(255,255,255,0.05))\'" onmouseout="this.style.background=\'' + bg + '\'">'
                              + '  <span style="cursor:pointer;flex:1;display:flex;align-items:center;gap:8px;" onclick="FileSelector._toggleFile(\'' + safePath + '\',\'' + safeName + '\',0)">' + selected + '<img src="/icons/ic_folder.svg" alt="" class="icon-sm"><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + name + '</span></span>'
                              + '  <button onclick="FileSelector._loadDir(\'' + safePath + '\')" style="padding:2px 8px;background:var(--glass,rgba(255,255,255,0.05));border:1px solid var(--border,#333);border-radius:4px;color:var(--text2,#aaa);cursor:pointer;font-size:11px;">进入 &rsaquo;</button>'
                              + '</div>';
                    } else {
                        html += '<div class="fs-item" onclick="FileSelector._loadDir(\'' + path.replace(/'/g, "\\'") + '\')" style="padding:8px 12px;cursor:pointer;border-radius:6px;display:flex;align-items:center;gap:8px;color:var(--text,#eee);" onmouseover="this.style.background=\'var(--glass,rgba(255,255,255,0.05))\'" onmouseout="this.style.background=\'\'">'
                              + '  <span><img src="/icons/ic_folder.svg" alt="" class="icon-sm"></span><span>' + name + '</span>'
                              + '</div>';
                    }
                } else if (!isDirMode) {
                    // 文件模式才显示文件
                    var ext = name.split('.').pop().toLowerCase();
                    if (extSet && Object.keys(extSet).length > 0 && !extSet[ext]) return; // 过滤不匹配的扩展名
                    var selected = _selectedPaths[path] ? '<img src="/icons/ic_check.svg" alt="" class="icon-sm"> ' : '⬜ ';
                    var bg = _selectedPaths[path] ? 'background:rgba(var(--accent-rgb,88,101,242),0.15);' : '';
                    html += '<div class="fs-item" onclick="FileSelector._toggleFile(\'' + path.replace(/'/g, "\\'") + '\',\'' + name.replace(/'/g, "\\'") + '\',' + size + ')" style="padding:8px 12px;cursor:pointer;border-radius:6px;display:flex;align-items:center;gap:8px;color:var(--text,#eee);' + bg + '" onmouseover="this.style.background=\'var(--glass,rgba(255,255,255,0.05))\'" onmouseout="this.style.background=\'' + bg + '\'">'
                          + '  <span>' + selected + '</span><span><img src="/icons/ic_file.svg" alt="" class="icon-sm"></span><span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + name + '</span>'
                          + '  <span style="font-size:11px;color:var(--text3,#888);">' + _formatSize(size) + '</span>'
                          + '</div>';
                }
            });

            if (!html) {
                html = '<div style="color:var(--text3,#888);padding:12px;">' + (isDirMode ? '当前目录无子文件夹' : '空目录') + '</div>';
            }
            listEl.innerHTML = html;
        })
        .catch(function(e) {
            listEl.innerHTML = '<div style="color:var(--danger,#f85149);padding:12px;">加载失败: ' + e.message + '</div>';
        });
    }

    // 目录模式：选择当前正在浏览的目录
    function _selectCurrentDir() {
        if (!_currentDir) {
            if (typeof showToast === 'function') showToast('已在根目录');
            else alert('已在根目录');
            return;
        }
        _selectedPaths = {};
        _selectedPaths[_currentDir] = { path: _currentDir, name: _currentDir.split('/').pop() || _currentDir, size: 0 };
        _confirm();
    }

    function _goUp() {
        if (!_currentDir) return;
        var parts = _currentDir.split('/').filter(Boolean);
        parts.pop();
        _loadDir(parts.join('/'));
    }

    function _toggleFile(path, name, size) {
        if (_selectedPaths[path]) {
            delete _selectedPaths[path];
        } else {
            if (!_opts.multiple) {
                _selectedPaths = {};
            }
            _selectedPaths[path] = { path: path, name: name, size: size };
        }
        _renderChips();
        _renderCount();
        // 刷新列表显示选中状态
        if (_currentDir) _loadDir(_currentDir);
    }

    function _renderChips() {
        var chipsEl = _overlay.querySelector('#fs_chips');
        var paths = Object.keys(_selectedPaths);
        if (paths.length === 0) {
            chipsEl.innerHTML = '<span style="color:var(--text3,#888);font-size:12px;">未选择文件</span>';
            return;
        }
        chipsEl.innerHTML = paths.map(function(p, i) {
            var f = _selectedPaths[p];
            return '<div style="display:inline-flex;align-items:center;gap:4px;padding:4px 10px;background:var(--glass,rgba(255,255,255,0.05));border:1px solid var(--border,#333);border-radius:14px;font-size:12px;max-width:200px;">'
                 + '  <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + f.name + '</span>'
                 + '  <button onclick="FileSelector._removePath(\'' + p.replace(/'/g, "\\'") + '\')" style="background:rgba(229,83,91,0.2);border:none;border-radius:50%;width:16px;height:16px;color:#f85149;cursor:pointer;font-size:11px;display:flex;align-items:center;justify-content:center;padding:0;">&times;</button>'
                 + '</div>';
        }).join('');
    }

    function _removePath(path) {
        delete _selectedPaths[path];
        _renderChips();
        _renderCount();
        if (_currentDir) _loadDir(_currentDir);
    }

    function _renderCount() {
        var count = Object.keys(_selectedPaths).length;
        _overlay.querySelector('#fs_selected_count').textContent = '已选 ' + count + ' 个';
    }

    function _confirm() {
        var files = Object.values(_selectedPaths);
        // 目录模式下，若未显式选中任何目录，则使用当前正在浏览的目录
        if (files.length === 0 && _opts.mode === 'dir' && _currentDir) {
            files = [{ path: _currentDir, name: _currentDir.split('/').pop() || _currentDir, size: 0 }];
        }
        if (files.length === 0) {
            if (typeof showToast === 'function') showToast('请先选择' + (_opts.mode === 'dir' ? '目录' : '文件'));
            else alert('请先选择' + (_opts.mode === 'dir' ? '目录' : '文件'));
            return;
        }
        close();
        if (_opts.onConfirm) _opts.onConfirm(files);
    }

    function _formatSize(bytes) {
        if (!bytes) return '';
        if (bytes < 1024) return bytes + 'B';
        if (bytes < 1024*1024) return (bytes/1024).toFixed(1) + 'KB';
        if (bytes < 1024*1024*1024) return (bytes/1024/1024).toFixed(1) + 'MB';
        return (bytes/1024/1024/1024).toFixed(2) + 'GB';
    }

    return {
        open: open,
        close: close,
        _addManual: _addManual,
        _toggleBrowser: _toggleBrowser,
        _loadDir: _loadDir,
        _goUp: _goUp,
        _toggleFile: _toggleFile,
        _removePath: _removePath,
        _confirm: _confirm,
        _selectCurrentDir: _selectCurrentDir
    };
})();

window.FileSelector = FileSelector;
