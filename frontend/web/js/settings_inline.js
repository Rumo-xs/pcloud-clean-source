/* settings_inline.js - 从 settings.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 658 行 */
/* 命名空间：PcloudSettings（IIFE 隔离，仅暴露 HTML onclick 必需函数） */
(function() {
'use strict';

// 转码已选文件列表：与 transcode.js（PcloudTranscode IIFE）共享同一数组
// transcode.js 先加载并挂载 window._selectedFilesForTranscode，此处取同一引用
// 修改必须原地操作（length=0 / push / splice），不可重新赋值，否则断开跨 IIFE 引用
var _selectedFilesForTranscode = window._selectedFilesForTranscode = window._selectedFilesForTranscode || [];

// 用户允许的目录列表（从API获取）
var _userAllowedPaths = [];

// 获取用户允许的目录
function fetchUserAllowedPaths(callback) {
    if (_userAllowedPaths.length > 0) {
        callback(_userAllowedPaths);
        return;
    }
    fetch('/api/file/paths')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (Array.isArray(data) && data.length > 0) {
                _userAllowedPaths = data.map(function(item) {
                    return typeof item === 'string' ? item : (item.path || '');
                }).filter(Boolean);
            }
            if (_userAllowedPaths.length === 0) {
                _userAllowedPaths = [''];
            }
            callback(_userAllowedPaths);
        })
        .catch(function() {
            callback(['']);
        });
}

function openFileSelectorForTranscode() {
    fetchUserAllowedPaths(function(paths) {
        var root = paths[0] || '';
        FileSelector.open({
            title: '选择视频文件',
            root: root,
            extensions: ['mp4','mkv','avi','mov','flv','wmv','webm','ts','m4v','rmvb','rm'],
            multiple: true,
            onConfirm: function(files) {
                files.forEach(function(f) {
                    var exists = _selectedFilesForTranscode.some(function(s) {
                        return (s.path || s) === f.path;
                    });
                    if (!exists) {
                        _selectedFilesForTranscode.push(f);
                    }
                });
                renderTranscodeFileList();
            }
        });
    });
}

// 视频搜索对话框
var _videoSearchDialog = null;
var _videoSearchResults = [];

function openVideoSearchForTranscode() {
    if (!_videoSearchDialog) {
        _videoSearchDialog = document.createElement('div');
        _videoSearchDialog.className = 'custom-dialog-overlay';
        _videoSearchDialog.style.cssText = 'display:none;position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,0.6);z-index:99999;align-items:center;justify-content:center;';
        _videoSearchDialog.innerHTML = ''
            + '<div class="custom-dialog-box" style="width:90%;max-width:700px;max-height:80vh;">'
            + '  <div class="custom-dialog-title"><img src="/icons/ic_search.svg" alt="" class="icon-sm"> 搜索视频文件</div>'
            + '  <div style="padding:12px 16px;border-bottom:1px solid var(--border,#333);">'
            + '    <div style="display:flex;gap:8px;margin-bottom:8px;">'
            + '      <input type="text" id="vs_keyword" placeholder="输入关键词搜索视频..." style="flex:1;padding:8px 12px;background:var(--glass,rgba(255,255,255,0.05));border:1px solid var(--border,#333);border-radius:8px;color:var(--text,#eee);font-size:13px;" onkeydown="if(event.key===\'Enter\')searchVideosForTranscode()">'
            + '      <select id="vs_format" style="padding:8px 12px;background:var(--glass,rgba(255,255,255,0.05));border:1px solid var(--border,#333);border-radius:8px;color:var(--text,#eee);font-size:13px;">'
            + '        <option value="">全部格式</option>'
            + '        <option value="mp4">MP4</option>'
            + '        <option value="mkv">MKV</option>'
            + '        <option value="avi">AVI</option>'
            + '        <option value="mov">MOV</option>'
            + '        <option value="flv">FLV</option>'
            + '        <option value="wmv">WMV</option>'
            + '        <option value="webm">WebM</option>'
            + '      </select>'
            + '      <select id="vs_codec" style="padding:8px 12px;background:var(--glass,rgba(255,255,255,0.05));border:1px solid var(--border,#333);border-radius:8px;color:var(--text,#eee);font-size:13px;" title="按视频编码筛选（首次会探测编码，可能较慢）">'
            + '        <option value="">全部编码</option>'
            + '        <option value="h264">H.264</option>'
            + '        <option value="hevc">H.265/HEVC</option>'
            + '        <option value="vp9">VP9</option>'
            + '        <option value="av1">AV1</option>'
            + '        <option value="mpeg4">MPEG-4</option>'
            + '        <option value="other">其他</option>'
            + '      </select>'
            + '      <button class="btn btn-sm btn-primary" onclick="searchVideosForTranscode()"><img src="/icons/ic_search.svg" alt="" class="icon-sm"> 搜索</button>'
            + '    </div>'
            + '    <div style="display:flex;gap:8px;align-items:center;">'
            + '      <span style="font-size:12px;color:var(--text3,#888);">排序:</span>'
            + '      <select id="vs_sort" style="padding:4px 8px;background:var(--glass,rgba(255,255,255,0.05));border:1px solid var(--border,#333);border-radius:6px;color:var(--text,#eee);font-size:12px;">'
            + '        <option value="name">文件名</option>'
            + '        <option value="size">大小</option>'
            + '        <option value="modified">修改时间</option>'
            + '      </select>'
            + '      <label style="display:flex;align-items:center;gap:4px;font-size:12px;color:var(--text,#eee);">'
            + '        <input type="checkbox" id="vs_desc" style="margin:0;"> 降序'
            + '      </label>'
            + '    </div>'
            + '  </div>'
            + '  <div id="vs_results" style="max-height:400px;overflow-y:auto;padding:8px 16px;">'
            + '    <div style="color:var(--text3,#888);text-align:center;padding:20px;">输入关键词开始搜索</div>'
            + '  </div>'
            + '  <div class="custom-dialog-buttons">'
            + '    <button class="btn btn-secondary" onclick="closeVideoSearchDialog()">取消</button>'
            + '    <button class="btn btn-primary" onclick="confirmVideoSearchSelection()"><img src="/icons/ic_check.svg" alt="" class="icon-sm"> 添加选中</button>'
            + '  </div>'
            + '</div>';
        _videoSearchDialog.addEventListener('click', function(e) {
            if (e.target === _videoSearchDialog) closeVideoSearchDialog();
        });
        document.body.appendChild(_videoSearchDialog);
    }
    _videoSearchResults = [];
    document.getElementById('vs_results').innerHTML = '<div style="color:var(--text3,#888);text-align:center;padding:20px;">输入关键词开始搜索</div>';
    _videoSearchDialog.style.display = 'flex';
}

function closeVideoSearchDialog() {
    if (_videoSearchDialog) _videoSearchDialog.style.display = 'none';
}

function searchVideosForTranscode() {
    var keyword = document.getElementById('vs_keyword').value.trim();
    var format = document.getElementById('vs_format').value;
    var codec = document.getElementById('vs_codec').value;
    var sort = document.getElementById('vs_sort').value;
    var desc = document.getElementById('vs_desc').checked ? 'desc' : 'asc';

    var url = '/api/video/list?per_page=50';
    if (keyword) url += '&keyword=' + encodeURIComponent(keyword);
    if (sort) url += '&sort_by=' + sort + '&sort_order=' + desc;
    if (codec) url += '&codec=' + encodeURIComponent(codec);

    // 编码筛选首次会探测每个视频，给用户更明确的等待提示
    var hint = codec ? '正在按编码筛选（首次探测可能较慢，已探测的会缓存）...' : '搜索中...';
    document.getElementById('vs_results').innerHTML = '<div style="color:var(--text3,#888);text-align:center;padding:20px;">' + hint + '</div>';

    fetch(url)
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (!data.success && !data.videos) {
                document.getElementById('vs_results').innerHTML = '<div style="color:var(--danger,#f85149);text-align:center;padding:20px;">搜索失败</div>';
                return;
            }
            var videos = data.videos || [];

            // 格式筛选（前端兜底，后端未传 format 参数）
            if (format) {
                videos = videos.filter(function(v) {
                    var ext = (v.name || '').split('.').pop().toLowerCase();
                    return ext === format.toLowerCase();
                });
            }

            _videoSearchResults = videos;
            renderVideoSearchResults(videos);
        })
        .catch(function(e) {
            document.getElementById('vs_results').innerHTML = '<div style="color:var(--danger,#f85149);text-align:center;padding:20px;">搜索错误: ' + e.message + '</div>';
        });
}

function renderVideoSearchResults(videos) {
    if (!videos || videos.length === 0) {
        document.getElementById('vs_results').innerHTML = '<div style="color:var(--text3,#888);text-align:center;padding:20px;">未找到匹配的视频</div>';
        return;
    }

    var html = '<div style="font-size:12px;color:var(--text3,#888);margin-bottom:8px;">找到 ' + videos.length + ' 个视频</div>';
    videos.forEach(function(v, i) {
        var size = v.size ? formatSize(v.size) : '';
        var selected = _selectedFilesForTranscode.some(function(s) { return (s.path || s) === v.path; });
        var bg = selected ? 'background:rgba(var(--accent-rgb,88,101,242),0.15);' : '';
        // 编码标签（后端在 codec 筛选时返回，否则为空）
        var codecTag = '';
        if (v.codec) {
            var codecLabel = _codecLabel(v.codec);
            codecTag = '<span style="font-size:10px;padding:1px 6px;border-radius:4px;background:var(--glass,rgba(255,255,255,0.08));color:var(--text2,#aaa);border:1px solid var(--border,#333);">' + codecLabel + '</span>';
        }
        html += '<div class="vs-item" data-index="' + i + '" onclick="toggleVideoSearchItem(' + i + ')" style="padding:8px 12px;cursor:pointer;border-radius:6px;display:flex;align-items:center;gap:8px;color:var(--text,#eee);' + bg + '" onmouseover="this.style.background=\'var(--glass,rgba(255,255,255,0.05))\'" onmouseout="this.style.background=\'' + bg + '\'">'
              + '  <span><img src="/icons/' + (selected ? 'ic_check' : 'ic_check2') + '.svg" alt="" class="icon-sm"></span>'
              + '  <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="' + (v.title || v.name) + '">' + (v.title || v.name) + '</span>'
              + codecTag
              + '  <span style="font-size:11px;color:var(--text3,#888);">' + size + '</span>'
              + '</div>';
    });
    document.getElementById('vs_results').innerHTML = html;
}

// ffprobe codec_name 转可读标签
function _codecLabel(codec) {
    var map = {
        'h264': 'H.264',
        'hevc': 'H.265',
        'vp9': 'VP9',
        'vp8': 'VP8',
        'av1': 'AV1',
        'mpeg4': 'MPEG-4',
        'mpeg2video': 'MPEG-2',
        'wmv1': 'WMV1',
        'wmv2': 'WMV2',
        'wmv3': 'WMV3'
    };
    return map[codec] || codec.toUpperCase();
}

function toggleVideoSearchItem(index) {
    var v = _videoSearchResults[index];
    if (!v) return;
    
    var exists = _selectedFilesForTranscode.some(function(s) {
        return (s.path || s) === v.path;
    });
    
    if (exists) {
        // 原地删除，保持 window 引用同步
        for (var i = _selectedFilesForTranscode.length - 1; i >= 0; i--) {
            var s = _selectedFilesForTranscode[i];
            if ((s.path || s) === v.path) {
                _selectedFilesForTranscode.splice(i, 1);
            }
        }
    } else {
        _selectedFilesForTranscode.push({ path: v.path, name: v.title || v.name, size: v.size || 0 });
    }
    
    renderVideoSearchResults(_videoSearchResults);
    renderTranscodeFileList();
}

function confirmVideoSearchSelection() {
    closeVideoSearchDialog();
    renderTranscodeFileList();
    showToast('已添加选中文件');
}

function formatSize(bytes) {
    if (!bytes || bytes <= 0) return '-';
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
    if (bytes < 1024 * 1024 * 1024) return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
    return (bytes / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
}

function onInheritMetadataChange() {
    var checked = document.getElementById('dlg_inherit_metadata').checked;
    if (checked) {
        // 继承元数据时强制：删除源文件 + 输出到原目录
        document.getElementById('dlg_delete_source').checked = true;
        document.getElementById('dlg_delete_source').disabled = true;
        document.getElementById('dlg_output_dir').value = '';
        document.getElementById('dlg_output_dir').disabled = true;
        document.getElementById('dlg_output_dir').placeholder = '自动保存到原视频目录';
        // 临时目录保持可用：源盘空间不足时可指定其他盘符目录存放瘦身临时文件
        var tempEl = document.getElementById('dlg_temp_dir');
        if (tempEl) tempEl.disabled = false;
    } else {
        document.getElementById('dlg_delete_source').disabled = false;
        document.getElementById('dlg_output_dir').disabled = false;
        document.getElementById('dlg_output_dir').placeholder = '留空=源文件目录';
        var tempEl2 = document.getElementById('dlg_temp_dir');
        if (tempEl2) tempEl2.disabled = false;
    }
}

// ===== 磁力下载设置 =====
function loadCiliSettings() {
    fetch('/api/gopeed/config')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (data.error) return;
            var el = function(id) { return document.getElementById(id); };
            if (el('cili_default_save_dir')) el('cili_default_save_dir').value = data.default_save_dir || '';
            if (el('cili_max_concurrent')) el('cili_max_concurrent').value = String(data.max_concurrent || 3);
            if (el('cili_scan_after_download')) el('cili_scan_after_download').checked = data.scan_after_download;
            if (el('cili_auto_move_to_library')) el('cili_auto_move_to_library').checked = data.auto_move_to_library;
            if (el('cili_library_dir')) el('cili_library_dir').value = data.library_dir || '';
            if (el('cili_security_scan_after_download')) el('cili_security_scan_after_download').checked = data.security_scan_after_download;
            if (el('cili_security_notify_on_threat')) el('cili_security_notify_on_threat').checked = data.security_notify_on_threat;
            if (el('cili_seed_enabled')) el('cili_seed_enabled').checked = data.seed_enabled || false;
            toggleCiliLibraryDir();
        })
        .catch(function() {});
}

function optimizeGopeedConfig() {
    if (!confirm('将应用下载加速配置（最大并发5、做种优化、22个Tracker），是否继续？')) return;
    showToast('正在应用加速配置...');
    fetch('/api/gopeed/optimize_config', { method: 'POST' })
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (data.ok) {
                showToast(data.message || '加速配置已应用');
            } else {
                showToast('应用失败: ' + (data.error || '未知错误'));
            }
        })
        .catch(function(e) {
            showToast('请求失败: ' + e.message);
        });
}

function saveCiliSetting(key, value) {
    var payload = {};
    payload[key] = value;
    fetch('/api/gopeed/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    })
    .then(function(r) { return r.json(); })
    .then(function(data) {
        if (data.success) {
            showToast('设置已保存');
        } else {
            showToast('保存失败: ' + (data.error || '未知错误'));
        }
    })
    .catch(function(e) {
        showToast('保存失败: ' + e.message);
    });
}

function checkCiliService() {
    var statusEl = document.getElementById('cili-service-status');
    if (statusEl) statusEl.textContent = '检测中...';
    fetch('/api/gopeed/status')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (data.error) {
                if (statusEl) statusEl.textContent = '未启动';
                return;
            }
            if (data.ok && data.status === 'running') {
                if (statusEl) statusEl.textContent = '运行中';
            } else {
                if (statusEl) statusEl.textContent = '未启动';
            }
        })
        .catch(function() {
            if (statusEl) statusEl.textContent = '未启动';
        });
}

function toggleCiliLibraryDir() {
    var enabled = document.getElementById('cili_auto_move_to_library');
    var row = document.getElementById('cili-library-dir-row');
    if (enabled && row) {
        row.style.display = enabled.checked ? 'flex' : 'none';
    }
}

window.loadCiliSettings = loadCiliSettings;
window.saveCiliSetting = saveCiliSetting;
window.checkCiliService = checkCiliService;
window.toggleCiliLibraryDir = toggleCiliLibraryDir;

// ===== 视频选择弹窗（数据源：集成清单索引 /api/video/list，服务端筛选+排序+分页） =====
var VP_PER_PAGE = 100;        // 常规页大小
var VP_CODEC_PER_PAGE = 30;   // 启用编码筛选时缩小页大小（编码需逐条探测，页越大越慢）
var _vpPageItems = [];        // 当前页条目
var _vpItemsById = {};        // path -> 条目（跨页累积，保留 _vpParams）
var _vpSelectedIds = {};      // path -> true（跨页保持选择）
var _vpPage = 1;
var _vpTotal = 0;
var _vpTotalPages = 0;
var _vpReqSeq = 0;
var _vpSearchTimer = null;

function _vpEnc(p) { return encodeURIComponent(p).replace(/'/g, '%27'); }

function _vpNormalize(v) {
    var name = v.name || '';
    var dot = name.lastIndexOf('.');
    return {
        path: v.path,
        name: name,
        title: (v.title && v.title !== name) ? v.title : '',
        size: v.size || 0,
        format: dot > 0 ? name.substring(dot + 1).toLowerCase() : '',
        scraped: !!v.scraped,
        codec: (v.codec || '').toLowerCase()
    };
}

function openVideoPickerDialog() {
    var dlg = document.getElementById('video-picker-dialog');
    if (!dlg) { showToast('视频选择器未加载'); return; }
    dlg.style.display = 'flex';
    _vpPageItems = [];
    _vpItemsById = {};
    _vpSelectedIds = {};
    _vpPage = 1;
    _vpTotal = 0;
    _vpTotalPages = 0;
    vpUpdateSelectedCount();
    vpLoadVideos(1);
}

function closeVideoPickerDialog(e) {
    if (e && e.target && e.target.id !== 'video-picker-dialog') {
        if (!e.target.closest('.video-picker-box')) return;
    }
    var dlg = document.getElementById('video-picker-dialog');
    if (dlg) dlg.style.display = 'none';
}

function vpSetLoading(loading) {
    var list = document.getElementById('vp_list');
    if (!list) return;
    if (loading) {
        list.innerHTML = '<div style="padding:40px;text-align:center;color:var(--text3);">加载视频列表中...</div>';
    }
}

function vpLoadVideos(page) {
    page = page || 1;
    var sort = document.getElementById('vp_sort').value || 'name';
    var order = document.getElementById('vp_order').value || 'asc';
    var fmt = document.getElementById('vp_format_filter').value;
    var codecSel = document.getElementById('vp_codec_filter');
    var codec = codecSel ? codecSel.value : 'all';
    var searchEl = document.getElementById('vp_search');
    var kw = searchEl ? (searchEl.value || '').trim() : '';

    var perPage = (codec && codec !== 'all') ? VP_CODEC_PER_PAGE : VP_PER_PAGE;
    var params = { sort_by: sort, sort_order: order, page: page, per_page: perPage };
    if (kw) params.keyword = kw;
    if (fmt && fmt !== 'all') params.format = fmt;
    if (codec && codec !== 'all') params.codec = codec;
    var qs = Object.keys(params).map(function(k) {
        return k + '=' + encodeURIComponent(params[k]);
    }).join('&');

    var seq = ++_vpReqSeq;
    vpSetLoading(true);
    fetch('/api/video/list?' + qs)
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (seq !== _vpReqSeq) return;  // 已有更新的请求在途，丢弃过期响应
            _vpPage = data.page || page;
            _vpTotal = data.count || 0;
            _vpTotalPages = data.total_pages || 0;
            _vpPageItems = (data.videos || []).map(function(v) {
                var item = _vpNormalize(v);
                var prev = _vpItemsById[item.path];
                if (prev && prev._vpParams) item._vpParams = prev._vpParams;
                _vpItemsById[item.path] = item;
                return item;
            });
            vpRenderList();
            vpUpdateSelectedCount();
        })
        .catch(function(e) {
            if (seq !== _vpReqSeq) return;
            _vpPageItems = [];
            var list = document.getElementById('vp_list');
            if (list) {
                list.innerHTML = '<div style="padding:40px;text-align:center;color:var(--error,#e74c3c);">加载失败: ' + e.message + '</div>';
            }
            vpRenderPager();
        });
}

function vpOnSearch() {
    clearTimeout(_vpSearchTimer);
    _vpSearchTimer = setTimeout(function() { vpLoadVideos(1); }, 300);
}

function vpOnSort() { vpLoadVideos(1); }
function vpOnFilter() { vpLoadVideos(1); }

function vpGoPage(delta) {
    var p = _vpPage + delta;
    if (p < 1 || (_vpTotalPages && p > _vpTotalPages)) return;
    vpLoadVideos(p);
}

function vpRenderList() {
    var list = document.getElementById('vp_list');
    if (!list) return;
    var stats = document.getElementById('vp_stats');
    var selCount = Object.keys(_vpSelectedIds).length;
    if (stats) stats.textContent = '匹配 ' + _vpTotal + ' 个视频 | 本页 ' + _vpPageItems.length + ' 个 | 已选 ' + selCount + ' 个';

    if (_vpPageItems.length === 0) {
        list.innerHTML = '<div style="padding:40px;text-align:center;color:var(--text3);">没有找到视频</div>';
        vpRenderPager();
        return;
    }

    var html = '';
    _vpPageItems.forEach(function(v) {
        html += vpRenderItem(v, !!_vpSelectedIds[v.path]);
    });
    list.innerHTML = html;
    vpRenderPager();
}

function vpRenderPager() {
    var el = document.getElementById('vp_pager');
    if (!el) return;
    if (_vpTotalPages <= 1) { el.innerHTML = ''; return; }
    var prevDis = _vpPage <= 1 ? ' disabled' : '';
    var nextDis = _vpPage >= _vpTotalPages ? ' disabled' : '';
    el.innerHTML =
        '<button class="btn btn-sm btn-secondary" onclick="vpGoPage(-1)"' + prevDis + '>上一页</button>' +
        '<span style="font-size:12px;color:var(--text3);">第 ' + _vpPage + ' / ' + _vpTotalPages + ' 页</span>' +
        '<button class="btn btn-sm btn-secondary" onclick="vpGoPage(1)"' + nextDis + '>下一页</button>';
}

function vpRenderItem(v, selected) {
    var sizeStr = formatSize(v.size || 0);
    var scrapedBadge = v.scraped
        ? '<span style="color:#2ecc71;font-size:11px;">● 已刮削</span>'
        : '<span style="color:#f39c12;font-size:11px;">○ 未刮削</span>';
    var title = v.title || '';
    var name = v.name || v.path || '';
    var displayName = title ? (title + ' <span style="color:var(--text3);font-size:11px;">(' + name + ')</span>') : name;

    var meta = [];
    if (v.format) meta.push(v.format.toUpperCase());
    if (v.codec) {
        var codecLabels = {'h264': 'H.264', 'hevc': 'H.265', 'av1': 'AV1', 'mpeg4': 'MPEG-4', 'vp9': 'VP9'};
        var codecLabel = codecLabels[v.codec] || v.codec.toUpperCase();
        // 编码能否直连按"本设备实测能力"判断（client_caps.js），不再静态标记 HEVC/AV1
        var caps = (window.ClientCaps && ClientCaps.get()) || null;
        var ckey = v.codec.toLowerCase();
        // caps 键位映射：hevc 的列表编码可能是 8bit(hevc8) 或 10bit(hevc10)，任一可播即不提示
        var cmap = {'h264': 'h264', 'hevc': 'hevc8', 'h265': 'hevc8', 'av1': 'av1', 'mpeg4': 'mpeg4', 'vp9': 'vp9'};
        var ck = cmap[ckey] || ckey;
        var codecSupported = caps ? (caps.codecs ? (!!caps.codecs[ck] || (ck === 'hevc8' && !!caps.codecs.hevc10)) : true) : null;
        // 仅当本设备实测不能播时才橙色高亮提示需要转码
        var codecColor = (codecSupported === false) ? '#f39c12' : 'var(--text2)';
        var tip = (codecSupported === false) ? ' title="本设备实测不支持该编码，播放需先转码"' : '';
        meta.push('<span style="color:' + codecColor + ';font-weight:600;"' + tip + '>' + codecLabel + '</span>');
    }
    if (v.bitrate && v.bitrate > 0) {
        var brKbps = Math.round(v.bitrate / 1000);
        meta.push(brKbps >= 1000 ? (brKbps / 1000).toFixed(1) + ' Mbps' : brKbps + ' Kbps');
    }
    meta.push(sizeStr);

    var metaHtml = meta.map(function(m) {
        return '<span style="background:var(--glass);padding:2px 6px;border-radius:4px;font-size:11px;margin-right:4px;">' + m + '</span>';
    }).join('');

    var checkIcon = selected ? '☑' : '☐';
    var ep = _vpEnc(v.path);

    // 单独转码参数
    var params = v._vpParams || {};
    var hasParams = Object.keys(params).length > 0;
    var paramBadge = hasParams ? '<span style="background:var(--accent);color:#fff;padding:1px 5px;border-radius:3px;font-size:10px;margin-left:4px;">自定义</span>' : '';

    var html = '<div class="vp-item" data-path="' + ep + '" style="padding:8px 10px;border:1px solid var(--border);border-radius:8px;margin-bottom:6px;' + (hasParams ? 'border-color:var(--accent);' : '') + '">' +
        '<div style="display:flex;align-items:center;gap:8px;cursor:pointer;" onclick="vpToggleItem(decodeURIComponent(\'' + ep + '\'))">' +
        '<span style="font-size:16px;">' + checkIcon + '</span>' +
        '<div style="flex:1;min-width:0;">' +
        '<div style="font-size:13px;font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + displayName + paramBadge + '</div>' +
        '<div style="margin-top:3px;">' + metaHtml + ' ' + scrapedBadge + '</div>' +
        '</div>' +
        '<button class="btn btn-sm btn-ghost" style="font-size:12px;padding:2px 6px;flex-shrink:0;" onclick="event.stopPropagation();vpToggleParams(decodeURIComponent(\'' + ep + '\'))" title="设置转码参数">⚙</button>' +
        '</div>';

    if (hasParams) {
        html += '<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:6px;padding-top:6px;border-top:1px dashed var(--border);align-items:center;">' +
            '<select class="form-input" style="flex:1;min-width:70px;font-size:12px;padding:3px 6px;" onchange="vpUpdateParam(decodeURIComponent(\'' + ep + '\'),\'output_format\',this.value)">' +
                '<option value="">格式(默认)</option>' +
                '<option value="mp4"' + (params.output_format === 'mp4' ? ' selected' : '') + '>MP4</option>' +
                '<option value="mkv"' + (params.output_format === 'mkv' ? ' selected' : '') + '>MKV</option>' +
                '<option value="mov"' + (params.output_format === 'mov' ? ' selected' : '') + '>MOV</option>' +
            '</select>' +
            '<select class="form-input" style="flex:1;min-width:70px;font-size:12px;padding:3px 6px;" onchange="vpUpdateParam(decodeURIComponent(\'' + ep + '\'),\'video_codec\',this.value)">' +
                '<option value="">编码(默认)</option>' +
                '<option value="libx264"' + (params.video_codec === 'libx264' ? ' selected' : '') + '>H.264</option>' +
                '<option value="libx265"' + (params.video_codec === 'libx265' ? ' selected' : '') + '>H.265</option>' +
                '<option value="copy"' + (params.video_codec === 'copy' ? ' selected' : '') + '>复制</option>' +
            '</select>' +
            '<select class="form-input" style="flex:1;min-width:70px;font-size:12px;padding:3px 6px;" onchange="vpUpdateParam(decodeURIComponent(\'' + ep + '\'),\'bitrate_mode\',this.value)">' +
                '<option value="">码率(默认)</option>' +
                '<option value="percent"' + (params.bitrate_mode === 'percent' ? ' selected' : '') + '>百分比</option>' +
                '<option value="value"' + (params.bitrate_mode === 'value' ? ' selected' : '') + '>指定</option>' +
                '<option value="crf"' + (params.bitrate_mode === 'crf' ? ' selected' : '') + '>CRF</option>' +
                '<option value="auto_crf"' + (params.bitrate_mode === 'auto_crf' ? ' selected' : '') + '>智能瘦身</option>' +
            '</select>' +
            '<input class="form-input" style="width:70px;font-size:12px;padding:3px 6px;" type="number" placeholder="值" value="' + (params.bitrate_value || '') + '" onchange="vpUpdateParam(decodeURIComponent(\'' + ep + '\'),\'bitrate_value\',this.value)">' +
            '<button class="btn btn-sm btn-ghost" style="font-size:11px;padding:2px 6px;" onclick="vpClearParams(decodeURIComponent(\'' + ep + '\'))">清除</button>' +
            '</div>';
    }

    html += '</div>';
    return html;
}

function vpToggleParams(path) {
    var v = _vpItemsById[path];
    if (!v) return;
    if (!v._vpParams) {
        // 从全局对话框设置初始化
        var dlgFmt = document.getElementById('dlg_output_format');
        var dlgCodec = document.getElementById('dlg_video_codec');
        var dlgBMode = document.getElementById('dlg_bitrate_mode');
        var dlgBVal = document.getElementById('dlg_bitrate_value');
        v._vpParams = {
            output_format: dlgFmt ? dlgFmt.value : '',
            video_codec: dlgCodec ? dlgCodec.value : '',
            bitrate_mode: dlgBMode ? dlgBMode.value : '',
            bitrate_value: dlgBVal ? dlgBVal.value : ''
        };
    } else {
        v._vpParams = {};
    }
    vpRenderList();
}

function vpUpdateParam(path, key, value) {
    var v = _vpItemsById[path];
    if (!v || !v._vpParams) return;
    if (value === '') {
        delete v._vpParams[key];
    } else {
        v._vpParams[key] = value;
    }
    // 清除空参数对象
    if (Object.keys(v._vpParams).length === 0) {
        delete v._vpParams;
    }
    vpRenderList();
}

function vpClearParams(path) {
    var v = _vpItemsById[path];
    if (!v) return;
    delete v._vpParams;
    vpRenderList();
}

function vpToggleItem(path) {
    if (_vpSelectedIds[path]) {
        delete _vpSelectedIds[path];
    } else {
        _vpSelectedIds[path] = true;
    }
    vpRenderList();
    vpUpdateSelectedCount();
}

function vpToggleSelectAll() {
    var allSelected = _vpPageItems.length > 0 && _vpPageItems.every(function(v) {
        return !!_vpSelectedIds[v.path];
    });
    _vpPageItems.forEach(function(v) {
        if (allSelected) {
            delete _vpSelectedIds[v.path];
        } else {
            _vpSelectedIds[v.path] = true;
        }
    });
    vpRenderList();
    vpUpdateSelectedCount();
}

function vpUpdateSelectedCount() {
    var count = Object.keys(_vpSelectedIds).length;
    var el = document.getElementById('vp_selected_count');
    if (el) el.textContent = count;
}

function vpConfirmSelection() {
    var paths = Object.keys(_vpSelectedIds);
    if (paths.length === 0) {
        showToast('请先选择视频');
        return;
    }

    var added = 0;
    paths.forEach(function(p) {
        var v = _vpItemsById[p];
        if (!v) return;
        var exists = _selectedFilesForTranscode.some(function(f) {
            return (f.path || f.id || f) === v.path;
        });
        if (exists) return;
        var item = {
            path: v.path,
            name: v.name,
            size: v.size,
            format: v.format,
            title: v.title || v.name
        };
        // 传递视频选择器中设置的单独转码参数
        if (v._vpParams && Object.keys(v._vpParams).length > 0) {
            item.transcode_settings = {};
            if (v._vpParams.output_format) item.transcode_settings.output_format = v._vpParams.output_format;
            if (v._vpParams.video_codec) item.transcode_settings.video_codec = v._vpParams.video_codec;
            if (v._vpParams.bitrate_mode) item.transcode_settings.bitrate_mode = v._vpParams.bitrate_mode;
            if (v._vpParams.bitrate_value) item.transcode_settings.bitrate_value = v._vpParams.bitrate_value;
        }
        _selectedFilesForTranscode.push(item);
        added++;
    });

    closeVideoPickerDialog();
    renderTranscodeFileList();
    showToast(added > 0 ? ('已添加 ' + added + ' 个视频到转码队列') : '所选视频均已在队列中');
}

function toggleTranscodeItemSettings(index) {
    var item = _selectedFilesForTranscode[index];
    if (!item) return;
    if (!item.transcode_settings) item.transcode_settings = {};
    var hasIndividual = Object.keys(item.transcode_settings).length > 0;

    if (!hasIndividual) {
        item.transcode_settings = {
            output_format: document.getElementById('dlg_output_format').value,
            video_codec: document.getElementById('dlg_video_codec').value,
            audio_codec: document.getElementById('dlg_audio_codec').value,
            bitrate_mode: document.getElementById('dlg_bitrate_mode').value,
            bitrate_value: document.getElementById('dlg_bitrate_value').value,
        };
    }
    renderTranscodeFileList();
}

function updateItemSetting(index, key, value) {
    var item = _selectedFilesForTranscode[index];
    if (!item) return;
    if (!item.transcode_settings) item.transcode_settings = {};
    item.transcode_settings[key] = value;
}

function clearItemSettings(index) {
    var item = _selectedFilesForTranscode[index];
    if (!item) return;
    item.transcode_settings = {};
    renderTranscodeFileList();
}

window.openVideoPickerDialog = openVideoPickerDialog;
window.closeVideoPickerDialog = closeVideoPickerDialog;
window.openFileSelectorForTranscode = openFileSelectorForTranscode;
window.openVideoSearchForTranscode = openVideoSearchForTranscode;
window.searchVideosForTranscode = searchVideosForTranscode;
window.closeVideoSearchDialog = closeVideoSearchDialog;
window.toggleVideoSearchItem = toggleVideoSearchItem;
window.confirmVideoSearchSelection = confirmVideoSearchSelection;
window.vpConfirmSelection = vpConfirmSelection;
window.vpToggleItem = vpToggleItem;
window.vpToggleSelectAll = vpToggleSelectAll;
window.vpOnSearch = vpOnSearch;
window.vpOnSort = vpOnSort;
window.vpOnFilter = vpOnFilter;
window.vpToggleParams = vpToggleParams;
window.vpUpdateParam = vpUpdateParam;
window.vpClearParams = vpClearParams;
window.vpGoPage = vpGoPage;
window.toggleTranscodeItemSettings = toggleTranscodeItemSettings;
window.updateItemSetting = updateItemSetting;
window.clearItemSettings = clearItemSettings;

// ===== PcloudSettings 命名空间 =====
window.PcloudSettings = {
    loadCiliSettings: loadCiliSettings,
    saveCiliSetting: saveCiliSetting,
    checkCiliService: checkCiliService,
    toggleCiliLibraryDir: toggleCiliLibraryDir,
    openVideoPickerDialog: openVideoPickerDialog,
    closeVideoPickerDialog: closeVideoPickerDialog,
    vpConfirmSelection: vpConfirmSelection,
    vpToggleItem: vpToggleItem,
    vpToggleSelectAll: vpToggleSelectAll,
    vpOnSearch: vpOnSearch,
    vpOnSort: vpOnSort,
    vpOnFilter: vpOnFilter,
    vpToggleParams: vpToggleParams,
    vpUpdateParam: vpUpdateParam,
    vpClearParams: vpClearParams,
    vpGoPage: vpGoPage,
    toggleTranscodeItemSettings: toggleTranscodeItemSettings,
    updateItemSetting: updateItemSetting,
    clearItemSettings: clearItemSettings
};

})();
