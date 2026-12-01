/**
 * 视频转码设置与任务管理
 * 命名空间：PcloudTranscode（IIFE 隔离，仅暴露 HTML onclick 必需函数）
 */
(function() {
'use strict';

var _transcodeSettings = null;
var _jobsCache = [];
var _currentFilter = '';
var _refreshTimer = null;
// 共享到 window，供 settings_inline.js（PcloudSettings IIFE）跨作用域访问
// 注意：后续修改必须原地操作（length=0 / push / splice），不可重新赋值，否则断开引用
var _selectedFilesForTranscode = window._selectedFilesForTranscode = window._selectedFilesForTranscode || [];

// ===== 页面初始化 =====
document.addEventListener('DOMContentLoaded', function() {
    loadTranscodeSettings();
    loadJobs();
    startAutoRefresh();
    initTranscodeFromUrl();
});

// ===== 根据 URL 参数初始化转码弹窗 =====
function initTranscodeFromUrl() {
    var params = new URLSearchParams(window.location.search);
    var tab = params.get('tab');
    if (tab) {
        switchSettingTab(tab);
    }
    if (params.get('open_transcode') === '1') {
        var videoPath = params.get('video_path');
        // 原地修改，保持 window 引用同步
        _selectedFilesForTranscode.length = 0;
        if (videoPath) {
            _selectedFilesForTranscode.push({ path: videoPath, name: videoPath.split('/').pop() });
        }
        openTranscodeDialog(_selectedFilesForTranscode);
    }
}

// ===== Tab 切换 =====
function switchSettingTab(tabName) {
    document.querySelectorAll('.settings-nav-item').forEach(function(el) {
        el.classList.toggle('active', el.dataset.tab === tabName);
    });
    document.querySelectorAll('.settings-tab').forEach(function(el) {
        el.style.display = el.id === 'tab-' + tabName ? 'block' : 'none';
    });
    if (tabName === 'video-mgr') {
        switchVideoMgrSubtab('transcode');
    }
    if (tabName === 'transcode-jobs') {
        // 兼容旧调用：如果 sidebar 已无独立 transcode-jobs 项，则跳转到 video-mgr 子标签
        var navItem = document.querySelector('.settings-nav-item[data-tab="transcode-jobs"]');
        if (!navItem) {
            switchSettingTab('video-mgr');
            switchVideoMgrSubtab('transcode-jobs');
        } else {
            loadJobs();
        }
    }
    if (tabName === 'books') {
        if (typeof switchBooksSubtab === 'function') switchBooksSubtab('workspace');
    }
    if (tabName === 'torrent') {
        if (typeof switchTorrentSubtab === 'function') switchTorrentSubtab('workspace');
    }
    if (tabName === 'cili') {
        if (typeof loadCiliSettings === 'function') loadCiliSettings();
        if (typeof checkCiliService === 'function') checkCiliService();
    }
    if (tabName === 'ai') {
        if (typeof initAiSettings === 'function') initAiSettings();
    }
    if (tabName === 'mtxt') {
        if (typeof initMtxtSettings === 'function') initMtxtSettings();
    }
    if (tabName === 'mtxt-reader') {
        if (typeof initMtxtReaderSettings === 'function') initMtxtReaderSettings();
    }
}

// ===== 视频管理子标签切换 =====
function switchVideoMgrSubtab(subtabName) {
    document.querySelectorAll('#tab-video-mgr .guaxiao-subnav-item').forEach(function(el) {
        el.classList.toggle('active', el.dataset.subtab === subtabName);
    });
    var subTabs = ['transcode', 'transcode-jobs', 'guaxiao', 'subtitle', 'playback'];
    subTabs.forEach(function(st) {
        var el = document.getElementById('video-mgr-subtab-' + st);
        if (el) el.style.display = st === subtabName ? 'block' : 'none';
    });
    if (subtabName === 'transcode') {
        startGpuStatusPolling();
    } else {
        stopGpuStatusPolling();
    }
    if (subtabName === 'transcode-jobs') {
        if (typeof loadJobs === 'function') loadJobs();
    }
    if (subtabName === 'subtitle') {
        if (typeof switchSubtab === 'function') switchSubtab('sub-has');
        if (typeof loadSubtitleList === 'function') loadSubtitleList();
    }
    if (subtabName === 'guaxiao') {
        if (typeof switchGuaxiaoSubtab === 'function') switchGuaxiaoSubtab('workspace');
    }
}
window.switchSettingTab = switchSettingTab;
window.switchVideoMgrSubtab = switchVideoMgrSubtab;

// ===== 设置加载与保存 =====
function loadTranscodeSettings() {
    fetch('/api/transcode/settings')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (data.success && data.settings) {
                _transcodeSettings = data.settings;
                applySettingsToUI(data.settings);
            }
        })
        .catch(function() {});
}

function applySettingsToUI(s) {
    var el = function(id) { return document.getElementById(id); };
    
    if (el('max_concurrent')) el('max_concurrent').value = s.max_concurrent;
    if (el('gpu_enabled')) el('gpu_enabled').checked = s.gpu_enabled;
    if (el('gpu_guard_enabled')) el('gpu_guard_enabled').checked = s.gpu_guard_enabled !== false;
    if (el('gpu_util_limit')) el('gpu_util_limit').value = s.gpu_util_limit || 80;
    if (el('gpu_mem_limit_mb')) el('gpu_mem_limit_mb').value = s.gpu_mem_limit_mb || 0;
    if (el('gpu_max_concurrent')) el('gpu_max_concurrent').value = s.gpu_max_concurrent || 1;
    if (el('gpu_pipeline_beta')) el('gpu_pipeline_beta').checked = s.hls_gpu_pipeline_beta === true;
    if (el('default_output_format')) el('default_output_format').value = s.default_output_format;
    if (el('default_codec')) el('default_codec').value = s.default_codec;
    if (el('default_bitrate_mode')) el('default_bitrate_mode').value = s.default_bitrate_mode;
    if (el('default_bitrate_value')) el('default_bitrate_value').value = s.default_bitrate_value;
    if (el('default_slim_level')) el('default_slim_level').value = s.default_slim_level || 'standard';
    if (el('default_output_dir')) el('default_output_dir').value = s.default_output_dir || '';
    if (el('default_temp_dir')) el('default_temp_dir').value = s.default_temp_dir || '';
    if (el('default_delete_source')) el('default_delete_source').checked = s.default_delete_source;
    
    // GPU 信息
    var gpuInfo = el('gpu-info');
    if (gpuInfo && s.gpu_available) {
        var g = s.gpu_available;
        if (g.available && g.encoders && g.encoders.length > 0) {
            gpuInfo.innerHTML = '<span class="gpu-status gpu-ok"><img src="/icons/ic_check.svg" alt="" class="icon-sm"> GPU可用: ' + 
                (g.name || '未知型号') + ' (' + g.encoders.join(', ') + ')</span>';
        } else {
            gpuInfo.innerHTML = '<span class="gpu-status gpu-no"><img src="/icons/ic_error.svg" alt="" class="icon-sm"> 当前系统未检测到 GPU 硬件编码器</span>';
        }
    }
    
    updateBitrateInput();
    refreshGpuStatus();
}

// ===== GPU 实时状态（设置页可见时 5s 轮询）=====
var _gpuStatusTimer = null;

function refreshGpuStatus() {
    var box = document.getElementById('gpu-live-status');
    if (!box) { return; }
    fetch('/api/transcode/gpu')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            var g = data.gpu;
            if (!g || !g.available) {
                box.innerHTML = '<span class="gpu-status gpu-no">未检测到 NVIDIA 显卡（资源保护不生效）</span>';
                return;
            }
            var limitTxt = g.mem_limit > 0 ? (g.mem_limit + ' MB') : '自动';
            box.innerHTML = '<span class="gpu-status gpu-ok">显卡占用 ' + g.load + '%'
                + '（核心 ' + g.util + '% / 编码 ' + g.enc + '% / 解码 ' + g.dec + '%）'
                + ' · 显存 ' + g.mem_used + ' / ' + g.mem_total + ' MB（上限 ' + limitTxt + '）</span>';
        })
        .catch(function() { box.textContent = '获取失败'; });
}

function startGpuStatusPolling() {
    if (_gpuStatusTimer) { refreshGpuStatus(); return; }
    refreshGpuStatus();
    _gpuStatusTimer = setInterval(function() {
        if (!document.getElementById('gpu-live-status')) { return; }
        refreshGpuStatus();
    }, 5000);
}

function stopGpuStatusPolling() {
    if (_gpuStatusTimer) {
        clearInterval(_gpuStatusTimer);
        _gpuStatusTimer = null;
    }
}

function updateBitrateInput() {
    var mode = document.getElementById('default_bitrate_mode').value;
    var desc = document.getElementById('bitrate_desc');
    var unit = document.getElementById('bitrate_unit');
    var input = document.getElementById('default_bitrate_value');
    var slimRow = document.getElementById('slim_level_row');
    var bitrateRow = input.closest('.setting-row');

    if (mode === 'percent') {
        desc.textContent = '原始码率的百分比（50%-200%）';
        unit.textContent = '%';
        if (bitrateRow) bitrateRow.style.display = '';
        if (slimRow) slimRow.style.display = 'none';
    } else if (mode === 'crf') {
        desc.textContent = '恒定质量因子（0-51，越小质量越高，H.265推荐24-30）';
        unit.textContent = 'CRF';
        var curVal = parseFloat(input.value);
        if (isNaN(curVal) || curVal <= 0 || curVal > 51) {
            if (_transcodeSettings && _transcodeSettings.default_crf_value) {
                input.value = _transcodeSettings.default_crf_value;
            } else {
                input.value = '26';
            }
            saveTranscodeSetting('default_bitrate_value', input.value);
        }
        if (bitrateRow) bitrateRow.style.display = '';
        if (slimRow) slimRow.style.display = 'none';
    } else if (mode === 'auto_crf') {
        desc.textContent = '系统自动分析视频并选择最优CRF值，只需选择瘦身档位即可';
        unit.textContent = '';
        if (bitrateRow) bitrateRow.style.display = 'none';
        if (slimRow) slimRow.style.display = '';
    } else {
        desc.textContent = '目标视频码率（kbps）';
        unit.textContent = 'kbps';
        if (bitrateRow) bitrateRow.style.display = '';
        if (slimRow) slimRow.style.display = 'none';
    }
}

function saveTranscodeSetting(key, value) {
    var data = {};
    data[key] = value;
    
    fetch('/api/transcode/settings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data)
    })
    .then(function(r) { return r.json(); })
    .then(function(resp) {
        if (resp.success) {
            _transcodeSettings = resp.settings;
            showToast('设置已保存');
        } else {
            showToast('保存失败: ' + (resp.error || '未知错误'));
        }
    })
    .catch(function(e) {
        showToast('保存失败: ' + e.message);
    });
}

function saveGpuPipelineEnabled(enabled) {
    saveTranscodeSetting('hls_gpu_pipeline_beta', enabled);
    showToast('GPU 管线已' + (enabled ? '启用' : '禁用') + '，重启服务后生效');
}

// ===== 任务列表 =====
var _lastJobsHash = '';
var _pageVisible = true;

function _jobsHash(jobs) {
    // 用 1 位小数精度触发更新：后端 progress 是浮点，整数 floor 会让 3s 内的微小前进被吞掉
    return jobs.map(function(j) {
        return j.job_id + ':' + j.status + ':' + (j.progress || 0).toFixed(1) + ':' + (j.speed || '');
    }).join('|');
}

// 判断两个 job 列表的"结构"是否一致（同 id 同顺序）。结构一致时可原地更新，否则需全量重建。
function _sameJobOrder(a, b) {
    if (a.length !== b.length) return false;
    for (var i = 0; i < a.length; i++) {
        if (a[i].job_id !== b[i].job_id) return false;
    }
    return true;
}

function loadJobs() {
    if (!_pageVisible) return;

    var url = '/api/transcode/jobs?limit=200';
    if (_currentFilter) {
        url += '&status=' + _currentFilter;
    }

    fetch(url)
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (!data.success) return;
            var newJobs = data.jobs || [];
            var newHash = _jobsHash(newJobs);
            if (newHash === _lastJobsHash) return;

            var list = document.getElementById('jobs-list');
            var canPatch = list && _sameJobOrder(_jobsCache, newJobs);

            _jobsCache = newJobs;
            _lastJobsHash = newHash;

            if (canPatch) {
                _patchJobsInPlace(_jobsCache);
            } else {
                renderJobs(_jobsCache);
            }
            updateJobStats(_jobsCache);
            _adjustRefreshInterval(_jobsCache);
        })
        .catch(function() {});
}

function _adjustRefreshInterval(jobs) {
    if (_refreshTimer) {
        clearInterval(_refreshTimer);
        _refreshTimer = null;
    }
    
    var hasRunning = jobs.some(function(j) { return j.status === 'running' || j.status === 'queued'; });
    var interval = hasRunning ? 3000 : 15000;
    
    _refreshTimer = setInterval(function() {
        var tab = document.querySelector('.settings-nav-item.active');
        if (tab) {
            var isJobsTab = tab.dataset.tab === 'transcode-jobs';
            var isVideoMgrWithJobs = tab.dataset.tab === 'video-mgr' && document.querySelector('#tab-video-mgr .guaxiao-subnav-item.active') && document.querySelector('#tab-video-mgr .guaxiao-subnav-item.active').dataset.subtab === 'transcode-jobs';
            if ((isJobsTab || isVideoMgrWithJobs) && _pageVisible) {
                loadJobs();
            }
        }
    }, interval);
}

// 页面可见性变化时暂停/恢复刷新
document.addEventListener('visibilitychange', function() {
    _pageVisible = !document.hidden;
});

function renderJobs(jobs) {
    var list = document.getElementById('jobs-list');
    if (!list) return;
    
    if (!jobs || jobs.length === 0) {
        list.innerHTML = '<div class="empty-state">' +
            '<div class="empty-icon"><img src="/icons/ic_file.svg" alt="" class="icon-lg"></div>' +
            '<div class="empty-text">暂无转码任务</div>' +
            '<div class="empty-hint">在视频列表或文件管理中选择视频，点击"格式转换"开始</div>' +
            '</div>';
        return;
    }
    
    var html = '';
    jobs.forEach(function(job) {
        var statusClass = 'status-' + job.status;
        var statusText = {
            'queued': '排队中',
            'running': '运行中',
            'completed': '已完成',
            'error': '失败',
            'cancelled': '已取消'
        }[job.status] || job.status;
        
        var progressBar = '';
        if (job.status === 'running' || job.status === 'completed') {
            var pct = Math.round(job.progress || 0);
            progressBar = '<div class="job-progress">' +
                '<div class="job-progress-bar" style="width:' + pct + '%"></div>' +
                '<span class="job-progress-text">' + pct + '%</span>' +
                '</div>';
        }
        
        var sizeBefore = job.size_before ? formatSize(job.size_before) : '-';
        var sizeAfter = job.size_after ? formatSize(job.size_after) : '-';
        
        var actions = '';
        if (job.status === 'queued' || job.status === 'running') {
            actions += '<button class="btn btn-small btn-danger" onclick="cancelJob(\'' + job.job_id + '\')">取消</button>';
        }
        if (job.status === 'completed' || job.status === 'error' || job.status === 'cancelled') {
            actions += '<button class="btn btn-small btn-secondary" onclick="removeJob(\'' + job.job_id + '\')">删除</button>';
        }
        
        var speedInfo = '';
        if (job.status === 'running' && job.speed) {
            speedInfo = '<span class="job-speed">' + job.speed + '</span>';
        }
        
        html += '<div class="job-card ' + statusClass + '" data-job-id="' + job.job_id + '">' +
            '<div class="job-header">' +
                '<div class="job-name" title="' + job.video_name + '">' + job.video_name + '</div>' +
                '<div class="job-status">' + statusText + '</div>' +
            '</div>' +
            progressBar +
            '<div class="job-info">' +
                '<span>格式: ' + job.output_format.toUpperCase() + '</span>' +
                '<span>编码: ' + job.video_codec + '</span>' +
                speedInfo +
            '</div>' +
            '<div class="job-sizes">' +
                '<span>源文件: ' + sizeBefore + '</span>' +
                (job.status === 'completed' ? '<span>输出: ' + sizeAfter + '</span>' : '') +
            '</div>' +
            (job.error_msg ? '<div class="job-error">错误: ' + job.error_msg.substring(0, 100) + '</div>' : '') +
            '<div class="job-actions">' + actions + '</div>' +
        '</div>';
    });
    
    list.innerHTML = html;
}

// 原地更新已有 job-card 的可变字段（进度/速度/状态/操作），避免 innerHTML 整块重建导致的闪烁与滚动复位。
// 仅在 job 列表结构未变时调用；结构变化仍走 renderJobs 全量重建。
function _patchJobsInPlace(jobs) {
    var statusTextMap = {
        'queued': '排队中',
        'running': '运行中',
        'completed': '已完成',
        'error': '失败',
        'cancelled': '已取消'
    };
    jobs.forEach(function(job) {
        var card = document.querySelector('.job-card[data-job-id="' + job.job_id + '"]');
        if (!card) return;

        // 状态类名
        var wantClass = 'status-' + job.status;
        if (!card.classList.contains(wantClass)) {
            card.className = 'job-card ' + wantClass;
        }

        // 状态文本
        var statusEl = card.querySelector('.job-status');
        var wantStatus = statusTextMap[job.status] || job.status;
        if (statusEl && statusEl.textContent !== wantStatus) {
            statusEl.textContent = wantStatus;
        }

        // 进度条：存在则更新宽度/文字；不存在且当前应显示则插入
        var shouldShowProgress = (job.status === 'running' || job.status === 'completed');
        var barWrap = card.querySelector('.job-progress');
        if (shouldShowProgress) {
            var pct = Math.round(job.progress || 0);
            if (!barWrap) {
                barWrap = document.createElement('div');
                barWrap.className = 'job-progress';
                barWrap.innerHTML = '<div class="job-progress-bar"></div><span class="job-progress-text"></span>';
                var header = card.querySelector('.job-header');
                if (header && header.nextSibling) {
                    card.insertBefore(barWrap, header.nextSibling);
                } else {
                    card.appendChild(barWrap);
                }
            }
            var bar = barWrap.querySelector('.job-progress-bar');
            var txt = barWrap.querySelector('.job-progress-text');
            if (bar) bar.style.width = pct + '%';
            if (txt && txt.textContent !== pct + '%') txt.textContent = pct + '%';
        } else if (barWrap) {
            barWrap.parentNode.removeChild(barWrap);
        }

        // 速度标签
        var infoRow = card.querySelector('.job-info');
        if (infoRow) {
            var speedEl = infoRow.querySelector('.job-speed');
            if (job.status === 'running' && job.speed) {
                if (!speedEl) {
                    speedEl = document.createElement('span');
                    speedEl.className = 'job-speed';
                    infoRow.appendChild(speedEl);
                }
                if (speedEl.textContent !== job.speed) speedEl.textContent = job.speed;
            } else if (speedEl) {
                speedEl.parentNode.removeChild(speedEl);
            }
        }

        // 输出大小（仅完成时显示）
        var sizesRow = card.querySelector('.job-sizes');
        if (sizesRow && job.status === 'completed' && job.size_after) {
            var afterSpan = sizesRow.querySelector('.size-after');
            var wantAfter = '输出: ' + formatSize(job.size_after);
            if (!afterSpan) {
                afterSpan = document.createElement('span');
                afterSpan.className = 'size-after';
                sizesRow.appendChild(afterSpan);
            }
            if (afterSpan.textContent !== wantAfter) afterSpan.textContent = wantAfter;
        }

        // 错误信息
        var errEl = card.querySelector('.job-error');
        if (job.error_msg) {
            if (!errEl) {
                errEl = document.createElement('div');
                errEl.className = 'job-error';
                var actionsEl = card.querySelector('.job-actions');
                if (actionsEl) {
                    card.insertBefore(errEl, actionsEl);
                } else {
                    card.appendChild(errEl);
                }
            }
            var wantErr = '错误: ' + job.error_msg.substring(0, 100);
            if (errEl.textContent !== wantErr) errEl.textContent = wantErr;
        } else if (errEl) {
            errEl.parentNode.removeChild(errEl);
        }

        // 操作按钮：根据状态切换 cancel/delete
        var actionsEl = card.querySelector('.job-actions');
        if (actionsEl) {
            var wantActions = '';
            if (job.status === 'queued' || job.status === 'running') {
                wantActions = '<button class="btn btn-small btn-danger" onclick="cancelJob(\'' + job.job_id + '\')">取消</button>';
            } else if (job.status === 'completed' || job.status === 'error' || job.status === 'cancelled') {
                wantActions = '<button class="btn btn-small btn-secondary" onclick="removeJob(\'' + job.job_id + '\')">删除</button>';
            }
            if (actionsEl.innerHTML !== wantActions) actionsEl.innerHTML = wantActions;
        }
    });
}

function updateJobStats(jobs) {
    var stats = { running: 0, queued: 0, completed: 0, error: 0 };
    jobs.forEach(function(j) {
        if (stats.hasOwnProperty(j.status)) {
            stats[j.status]++;
        }
    });
    
    var r = document.getElementById('stat-running');
    var q = document.getElementById('stat-queued');
    var c = document.getElementById('stat-completed');
    var e = document.getElementById('stat-error');
    var b = document.getElementById('video-mgr-jobs-badge');
    
    if (r) r.textContent = stats.running;
    if (q) q.textContent = stats.queued;
    if (c) c.textContent = stats.completed;
    if (e) e.textContent = stats.error;
    if (b) {
        var total = stats.running + stats.queued;
        b.style.display = total > 0 ? 'inline-block' : 'none';
        b.textContent = total;
    }
}

function filterJobs(btn, status) {
    _currentFilter = status;
    document.querySelectorAll('.filter-btn').forEach(function(b) {
        b.classList.toggle('active', b === btn);
    });
    loadJobs();
}

function refreshJobs() {
    loadJobs();
    showToast('已刷新');
}

function cancelJob(jobId) {
    if (!confirm('确定取消这个转码任务吗？')) return;
    fetch('/api/transcode/jobs/' + jobId + '/cancel', { method: 'POST' })
        .then(function() { loadJobs(); });
}

function removeJob(jobId) {
    if (!confirm('确定删除这个任务记录吗？')) return;
    fetch('/api/transcode/jobs/' + jobId, { method: 'DELETE' })
        .then(function() { loadJobs(); });
}

function clearFinishedJobs() {
    if (!confirm('确定清除所有已完成/失败/取消的任务记录吗？')) return;
    fetch('/api/transcode/jobs/clear_finished', { method: 'POST' })
        .then(function() { loadJobs(); showToast('已清除'); });
}

function startAutoRefresh() {
    if (_refreshTimer) clearInterval(_refreshTimer);
    _refreshTimer = setInterval(function() {
        var tab = document.querySelector('.settings-nav-item.active');
        if (tab) {
            var isJobsTab = tab.dataset.tab === 'transcode-jobs';
            var isVideoMgrWithJobs = tab.dataset.tab === 'video-mgr' && document.querySelector('#tab-video-mgr .guaxiao-subnav-item.active') && document.querySelector('#tab-video-mgr .guaxiao-subnav-item.active').dataset.subtab === 'transcode-jobs';
            if ((isJobsTab || isVideoMgrWithJobs) && _pageVisible) {
                loadJobs();
            }
        }
    }, 5000);
}

// ===== 转码对话框（从视频/文件页调用） =====
function openTranscodeDialog(files) {
    // 原地修改，保持 window 引用同步
    _selectedFilesForTranscode.length = 0;
    if (Array.isArray(files)) {
        for (var i = 0; i < files.length; i++) {
            _selectedFilesForTranscode.push(files[i]);
        }
    }

    renderTranscodeFileList();
    
    if (_transcodeSettings) {
        var s = _transcodeSettings;
        document.getElementById('dlg_output_format').value = s.default_output_format;
        document.getElementById('dlg_video_codec').value = s.default_codec;
        document.getElementById('dlg_bitrate_mode').value = s.default_bitrate_mode;
        if (s.default_bitrate_mode === 'crf') {
            document.getElementById('dlg_bitrate_value').value = s.default_crf_value || '26';
        } else {
            document.getElementById('dlg_bitrate_value').value = s.default_bitrate_value;
        }
        document.getElementById('dlg_slim_level').value = s.default_slim_level || 'standard';
        document.getElementById('dlg_output_dir').value = s.default_output_dir || '';
        var dlgTempEl = document.getElementById('dlg_temp_dir');
        if (dlgTempEl) dlgTempEl.value = s.default_temp_dir || '';
        document.getElementById('dlg_delete_source').checked = s.default_delete_source;
        // 初始化编码器联动状态
        if (typeof onDlgCodecChange === 'function') onDlgCodecChange();
        updateDlgBitrateUnit();
    }
    
    document.getElementById('transcode-dialog').style.display = 'flex';
    
    // 初始化预估
    setTimeout(function() {
        if (typeof refreshEstimate === 'function') refreshEstimate();
    }, 100);
}

function renderTranscodeFileList() {
    var list = document.getElementById('transcode-file-list');
    if (!list) return;
    
    if (!_selectedFilesForTranscode || _selectedFilesForTranscode.length === 0) {
        list.innerHTML = '<div class="file-count" style="color:#6b7a94;">未选择任何文件，请在上方输入框添加或从视频列表选择</div>';
        return;
    }
    
    list.innerHTML = '<div class="file-count">已选择 <b>' + _selectedFilesForTranscode.length + '</b> 个文件（在下方为每个视频单独设置转码参数）：</div>' +
        _selectedFilesForTranscode.map(function(f, index) {
            var name = f.name || f.path || f;
            if (name.indexOf('/') >= 0) name = name.split('/').pop();
            var size = f.size ? formatSize(f.size) : '';
            var meta = [];
            if (f.format) meta.push(f.format);
            if (f.resolution) meta.push(f.resolution);
            if (meta.length > 0) meta = ' <span style="color:var(--text3);font-size:11px;">' + meta.join(' · ') + '</span>';
            else meta = '';
            var sizeHtml = size ? ' <span style="color:var(--text3);font-size:11px;">' + size + '</span>' : '';

            var settings = f.transcode_settings || {};
            var hasIndividual = Object.keys(settings).length > 0;

            var row = '<div class="transcode-file-row" style="border:1px solid var(--border);border-radius:8px;padding:8px 10px;margin-bottom:6px;' + (hasIndividual ? 'border-color:var(--accent);' : '') + '">' +
                '<div style="display:flex;align-items:center;gap:8px;">' +
                '<span style="font-size:13px;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">' + name + meta + sizeHtml + '</span>' +
                '<button class="btn btn-sm btn-ghost" onclick="toggleTranscodeItemSettings(' + index + ')">' + (hasIndividual ? '自定义 ▾' : '默认 ▸') + '</button>' +
                '<button class="btn btn-sm btn-ghost" onclick="removeTranscodeFile(' + index + ')">×</button>' +
                '</div>';

            if (hasIndividual) {
                row += '<div class="transcode-item-settings" id="item-settings-' + index + '" style="display:flex;flex-wrap:wrap;gap:6px;margin-top:6px;padding-top:6px;border-top:1px solid var(--border);">' +
                    '<select class="form-input" style="flex:1;min-width:80px;font-size:12px;padding:4px;" onchange="updateItemSetting(' + index + ',\'output_format\',this.value)">' +
                        '<option value="">格式</option>' +
                        '<option value="mp4"' + (settings.output_format === 'mp4' ? ' selected' : '') + '>MP4</option>' +
                        '<option value="mkv"' + (settings.output_format === 'mkv' ? ' selected' : '') + '>MKV</option>' +
                        '<option value="mov"' + (settings.output_format === 'mov' ? ' selected' : '') + '>MOV</option>' +
                    '</select>' +
                    '<select class="form-input" style="flex:1;min-width:80px;font-size:12px;padding:4px;" onchange="updateItemSetting(' + index + ',\'video_codec\',this.value)">' +
                        '<option value="">编码</option>' +
                        '<option value="libx264"' + (settings.video_codec === 'libx264' ? ' selected' : '') + '>H.264</option>' +
                        '<option value="libx265"' + (settings.video_codec === 'libx265' ? ' selected' : '') + '>H.265</option>' +
                        '<option value="copy"' + (settings.video_codec === 'copy' ? ' selected' : '') + '>复制</option>' +
                    '</select>' +
                    '<select class="form-input" style="flex:1;min-width:80px;font-size:12px;padding:4px;" onchange="updateItemSetting(' + index + ',\'bitrate_mode\',this.value)">' +
                        '<option value="">码率</option>' +
                        '<option value="percent"' + (settings.bitrate_mode === 'percent' ? ' selected' : '') + '>百分比</option>' +
                        '<option value="value"' + (settings.bitrate_mode === 'value' ? ' selected' : '') + '>指定</option>' +
                        '<option value="crf"' + (settings.bitrate_mode === 'crf' ? ' selected' : '') + '>CRF</option>' +
                    '</select>' +
                    '<input class="form-input" style="width:80px;font-size:12px;padding:4px;" type="number" placeholder="值" value="' + (settings.bitrate_value || '') + '" onchange="updateItemSetting(' + index + ',\'bitrate_value\',this.value)">' +
                    '<button class="btn btn-sm btn-ghost" onclick="clearItemSettings(' + index + ')">清除</button>' +
                    '</div>';
            } else {
                row += '<div class="transcode-item-settings" id="item-settings-' + index + '" style="display:none;"></div>';
            }

            row += '</div>';
            return row;
        }).join('');
    
    // 文件列表变化时触发预估
    debounceEstimate();
}

function toggleTranscodeItemSettings(index) {
    var item = _selectedFilesForTranscode[index];
    if (!item) return;
    if (!item.transcode_settings) item.transcode_settings = {};
    var hasIndividual = Object.keys(item.transcode_settings).length > 0;

    if (!hasIndividual) {
        // 从全局设置初始化
        var s = _transcodeSettings || {};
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

window.toggleTranscodeItemSettings = toggleTranscodeItemSettings;
window.updateItemSetting = updateItemSetting;
window.clearItemSettings = clearItemSettings;

function addTranscodeFile() {
    var input = document.getElementById('dlg_add_file_path');
    if (!input) return;
    
    var paths = input.value.split(/[,;，；\n]/).map(function(p) { return p.trim(); }).filter(Boolean);
    if (paths.length === 0) return;
    
    paths.forEach(function(path) {
        var exists = _selectedFilesForTranscode.some(function(f) {
            return (f.path || f) === path;
        });
        if (!exists) {
            _selectedFilesForTranscode.push({ path: path, name: path.split('/').pop() });
        }
    });
    
    input.value = '';
    renderTranscodeFileList();
}

function removeTranscodeFile(index) {
    _selectedFilesForTranscode.splice(index, 1);
    renderTranscodeFileList();
}

function closeTranscodeDialog(e) {
    if (e && e.target && e.target.id !== 'transcode-dialog') {
        // 点击内部不关闭
        if (!e.target.closest('.transcode-dialog-box')) return;
    }
    document.getElementById('transcode-dialog').style.display = 'none';
}

function onDlgCodecChange() {
    var codec = document.getElementById('dlg_video_codec').value;
    var bitrateMode = document.getElementById('dlg_bitrate_mode');
    var bitrateValue = document.getElementById('dlg_bitrate_value');
    var slimLevel = document.getElementById('dlg_slim_level');
    var slimRow = document.getElementById('dlg_slim_level_row');
    var bitrateRow = bitrateMode.closest('.param-row');
    var bitrateValRow = bitrateValue.closest('.param-row');

    if (codec === 'copy') {
        // copy 模式：码率/CRF/瘦身 全部无意义，禁用并提示
        bitrateMode.disabled = true;
        bitrateValue.disabled = true;
        if (slimLevel) slimLevel.disabled = true;
        bitrateRow.style.opacity = '0.5';
        if (bitrateValRow) bitrateValRow.style.opacity = '0.5';
        if (slimRow) slimRow.style.opacity = '0.5';
        // 给用户提示（通过 toast）
        var prevToast = document.getElementById('codec-copy-toast');
        if (prevToast) prevToast.remove();
        var t = document.createElement('div');
        t.id = 'codec-copy-toast';
        t.className = 'toast';
        t.textContent = '提示："直接复制"模式不进行重新编码，码率/CRF设置不生效';
        t.style.cssText = 'position:fixed;top:80px;left:50%;transform:translateX(-50%);background:rgba(243,156,18,0.95);color:#fff;padding:8px 16px;border-radius:8px;z-index:99999;font-size:13px;';
        document.body.appendChild(t);
        setTimeout(function() { if (t.parentNode) t.remove(); }, 4000);
    } else {
        bitrateMode.disabled = false;
        bitrateValue.disabled = false;
        if (slimLevel) slimLevel.disabled = false;
        bitrateRow.style.opacity = '1';
        if (bitrateValRow) bitrateValRow.style.opacity = '1';
        if (slimRow) slimRow.style.opacity = '1';
    }
    updateDlgBitrateUnit();
    debounceEstimate();
}
window.onDlgCodecChange = onDlgCodecChange;

function updateDlgBitrateUnit() {
    var codec = document.getElementById('dlg_video_codec').value;
    var mode = document.getElementById('dlg_bitrate_mode').value;
    var label = document.getElementById('dlg_bitrate_label');
    var unit = document.getElementById('dlg_bitrate_unit');
    var input = document.getElementById('dlg_bitrate_value');
    var slimRow = document.getElementById('dlg_slim_level_row');
    var bitrateRow = label.closest('.param-row');
    var codecSelect = document.getElementById('dlg_video_codec');
    var copyOption = codecSelect ? codecSelect.querySelector('option[value="copy"]') : null;

    // copy 编码模式下，码率行保持禁用态的隐藏逻辑
    if (codec === 'copy') {
        bitrateRow.style.display = '';
        if (slimRow) slimRow.style.display = '';
        return;
    }

    // CRF/auto_crf 模式下 copy 编码无意义，禁用该选项
    var isCrfMode = (mode === 'crf' || mode === 'auto_crf');
    if (copyOption) {
        copyOption.disabled = isCrfMode;
    }
    if (isCrfMode && codecSelect && codecSelect.value === 'copy') {
        codecSelect.value = 'libx264';
    }

    if (mode === 'percent') {
        label.textContent = '目标码率';
        unit.textContent = '%';
        bitrateRow.style.display = '';
        if (slimRow) slimRow.style.display = 'none';
    } else if (mode === 'crf') {
        label.textContent = 'CRF 质量';
        unit.textContent = 'CRF';
        bitrateRow.style.display = '';
        if (slimRow) slimRow.style.display = 'none';
        if (parseFloat(input.value) > 51 || parseFloat(input.value) <= 0 || isNaN(parseFloat(input.value))) {
            input.value = '26';
        }
    } else if (mode === 'auto_crf') {
        label.textContent = '瘦身档位';
        unit.textContent = '';
        bitrateRow.style.display = 'none';
        if (slimRow) slimRow.style.display = '';
    } else {
        label.textContent = '目标码率';
        unit.textContent = 'kbps';
        bitrateRow.style.display = '';
        if (slimRow) slimRow.style.display = 'none';
    }
    debounceEstimate();
}

function startTranscode() {
    if (!_selectedFilesForTranscode || _selectedFilesForTranscode.length === 0) {
        showToast('请先选择文件');
        return;
    }

    var globalParams = {
        output_format: document.getElementById('dlg_output_format').value,
        video_codec: document.getElementById('dlg_video_codec').value,
        audio_codec: document.getElementById('dlg_audio_codec').value,
        bitrate_mode: document.getElementById('dlg_bitrate_mode').value,
        bitrate_value: document.getElementById('dlg_bitrate_value').value,
        slim_level: document.getElementById('dlg_slim_level').value,
        output_dir: document.getElementById('dlg_output_dir').value.trim(),
        temp_dir: (document.getElementById('dlg_temp_dir') ? document.getElementById('dlg_temp_dir').value.trim() : ''),
        delete_source: document.getElementById('dlg_delete_source').checked,
        inherit_metadata: document.getElementById('dlg_inherit_metadata').checked,
    };

    var paths = _selectedFilesForTranscode.map(function(f) {
        return typeof f === 'string' ? f : (f.path || f.video_path || '');
    }).filter(Boolean);

    if (paths.length === 0) {
        showToast('没有有效的文件路径');
        return;
    }

    var items = _selectedFilesForTranscode.map(function(f) {
        var p = typeof f === 'string' ? f : (f.path || f.video_path || '');
        var item = { path: p };
        if (f && f.transcode_settings && Object.keys(f.transcode_settings).length > 0) {
            for (var k in f.transcode_settings) {
                if (f.transcode_settings[k]) item[k] = f.transcode_settings[k];
            }
        }
        return item;
    });

    var payload = {
        paths: paths,
        items: items,
        output_format: globalParams.output_format,
        video_codec: globalParams.video_codec,
        audio_codec: globalParams.audio_codec,
        bitrate_mode: globalParams.bitrate_mode,
        bitrate_value: globalParams.bitrate_value,
        slim_level: globalParams.slim_level,
        output_dir: globalParams.output_dir,
        temp_dir: globalParams.temp_dir,
        delete_source: globalParams.delete_source,
        inherit_metadata: globalParams.inherit_metadata,
    };

    showToast('正在提交任务...');

    fetch('/api/transcode/jobs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
    })
    .then(function(r) { return r.json(); })
    .then(function(data) {
        if (data.success) {
            closeTranscodeDialog();
            showToast('已提交 ' + data.created + ' 个转码任务');
            setTimeout(function() {
                window.location.href = '/settings/video-mgr?tab=transcode-jobs';
            }, 500);
        } else {
            showToast('提交失败: ' + (data.error || '未知错误'));
        }
    })
    .catch(function(e) {
        showToast('提交失败: ' + e.message);
    });
}

// ===== 工具函数 =====
function formatSize(bytes) {
    if (!bytes || bytes <= 0) return '-';
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
    if (bytes < 1024 * 1024 * 1024) return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
    return (bytes / (1024 * 1024 * 1024)).toFixed(2) + ' GB';
}

// showToast 已统一由 utils.js 提供，此处不再重复定义。

// ===== 预估输出大小 =====
var _estimateTimer = null;
var _estimateReqId = 0;

function refreshEstimate() {
    if (!_selectedFilesForTranscode || _selectedFilesForTranscode.length === 0) {
        document.getElementById('transcode-estimate').style.display = 'none';
        return;
    }
    
    var video = _selectedFilesForTranscode[0];
    var videoPath = video.path || video.video_path || '';
    if (!videoPath) {
        document.getElementById('transcode-estimate').style.display = 'none';
        return;
    }
    
    var codec = document.getElementById('dlg_video_codec').value;
    var bitrateMode = document.getElementById('dlg_bitrate_mode').value;
    var bitrateValue = document.getElementById('dlg_bitrate_value').value;
    var outputFormat = document.getElementById('dlg_output_format').value;
    var slimLevel = document.getElementById('dlg_slim_level') ? document.getElementById('dlg_slim_level').value : 'standard';
    
    // 显示加载状态
    var estimateEl = document.getElementById('transcode-estimate');
    var contentEl = document.getElementById('estimate-content');
    estimateEl.style.display = 'block';
    contentEl.innerHTML = '<div class="estimate-loading">计算中...</div>';
    
    var reqId = ++_estimateReqId;
    
    fetch('/api/transcode/estimate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            video_path: videoPath,
            video_codec: codec,
            bitrate_mode: bitrateMode,
            bitrate_value: bitrateValue,
            output_format: outputFormat,
            slim_level: slimLevel,
        })
    })
    .then(function(r) { return r.json(); })
    .then(function(data) {
        // 忽略过期请求
        if (reqId !== _estimateReqId) return;
        
        if (data.success) {
            renderEstimate(data);
        } else {
            contentEl.innerHTML = '<div class="estimate-note">预估失败: ' + (data.error || '未知错误') + '</div>';
        }
    })
    .catch(function(e) {
        if (reqId !== _estimateReqId) return;
        contentEl.innerHTML = '<div class="estimate-note">预估计算失败</div>';
    });
}

function renderEstimate(data) {
    var contentEl = document.getElementById('estimate-content');
    var info = data.video_info || {};
    var compressionClass = 'success';
    var compressionText = data.compression_ratio;
    
    // 判断压缩效果
    var ratio = parseFloat(data.compression_ratio);
    if (ratio > 1) {
        compressionClass = 'danger';
        compressionText = data.compression_ratio + ' (变大!)';
    } else if (ratio > 0.9) {
        compressionClass = 'warning';
        compressionText = data.compression_ratio + ' (几乎不变)';
    } else if (ratio <= 0.5) {
        compressionClass = 'success';
        compressionText = data.compression_ratio + ' (压缩良好)';
    }
    
    var html = '';
    html += '<div class="estimate-item"><span class="label">源文件</span><span class="value">' + data.source_size + '</span></div>';
    html += '<div class="estimate-item"><span class="label">预估输出</span><span class="value highlight">' + data.estimated_size + '</span></div>';
    html += '<div class="estimate-item"><span class="label">源视频码率</span><span class="value">' + (info.bitrate || '-') + '</span></div>';
    html += '<div class="estimate-item"><span class="label">目标码率</span><span class="value">' + data.target_bitrate + '</span></div>';
    html += '<div class="estimate-item"><span class="label">视频时长</span><span class="value">' + (info.duration || '-') + '</span></div>';
    html += '<div class="estimate-item"><span class="label">压缩比</span><span class="value ' + compressionClass + '">' + compressionText + '</span></div>';
    
    if (data.note) {
        html += '<div class="estimate-note">' + data.note + '</div>';
    }
    
    contentEl.innerHTML = html;
}

function debounceEstimate() {
    if (_estimateTimer) {
        clearTimeout(_estimateTimer);
    }
    _estimateTimer = setTimeout(function() {
        refreshEstimate();
    }, 300);
}

// 视频选择弹窗（vp* 系列函数与状态变量）已迁移到 settings_inline.js
// settings.html 同时引用本文件与 settings_inline.js，为避免同页重复定义冲突，此处不再保留。
// 如需在非 settings 页面使用，请额外引入 settings_inline.js。

// ===== 暴露到全局（HTML onclick / onchange / oninput 直接调用） =====
var PcloudTranscode = {
    switchSettingTab: switchSettingTab,
    switchVideoMgrSubtab: switchVideoMgrSubtab,
    saveTranscodeSetting: saveTranscodeSetting,
    saveGpuPipelineEnabled: saveGpuPipelineEnabled,
    updateBitrateInput: updateBitrateInput,
    filterJobs: filterJobs,
    clearFinishedJobs: clearFinishedJobs,
    openTranscodeDialog: openTranscodeDialog,
    refreshJobs: refreshJobs,
    closeTranscodeDialog: closeTranscodeDialog,
    addTranscodeFile: addTranscodeFile,
    removeTranscodeFile: removeTranscodeFile,
    startTranscode: startTranscode,
    cancelJob: cancelJob,
    removeJob: removeJob,
    toggleTranscodeItemSettings: toggleTranscodeItemSettings,
    updateItemSetting: updateItemSetting,
    clearItemSettings: clearItemSettings,
    onDlgCodecChange: onDlgCodecChange,
    refreshEstimate: refreshEstimate,
    debounceEstimate: debounceEstimate,
    renderTranscodeFileList: renderTranscodeFileList,
    refreshGpuStatus: refreshGpuStatus
};
window.PcloudTranscode = PcloudTranscode;
// 向后兼容：HTML 内联事件仍使用裸函数名
Object.keys(PcloudTranscode).forEach(function(name) {
    window[name] = PcloudTranscode[name];
});

})();

