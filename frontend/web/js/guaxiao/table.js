/**
 * guaxiao/table.js - 数据表格（WPS 风格电子表格/筛选/排序/透视/导出/行勾选）
 * 拆分自原 guaxiao.js，保持全局函数作用域供 HTML onclick 直接调用
 */

// ===== 子菜单切换 =====
function switchGuaxiaoSubtab(name) {
    var items = document.querySelectorAll('.guaxiao-subnav-item');
    items.forEach(function(el) {
        el.classList.toggle('active', el.getAttribute('data-subtab') === name);
    });
    document.getElementById('guaxiao-subtab-workspace').style.display = name === 'workspace' ? '' : 'none';
    document.getElementById('guaxiao-subtab-config').style.display = name === 'config' ? '' : 'none';
    var tblTab = document.getElementById('guaxiao-subtab-table');
    if (tblTab) tblTab.style.display = name === 'table' ? '' : 'none';
    if (name === 'config') loadGuaxiaoSites();
    if (name === 'table') {
        loadDynamicGroupsConfig();
        loadGuaxiaoTable(true);
        bindGxTableHeaderSort();
    }
}

/* ==================================================================
 * ===== 刮削数据表 / WPS 风格电子表格 / 筛选 / 透视 / 导出 =====
 * ================================================================== */
var _gxtbl = {
    page: 1,
    perPage: 100,
    sortBy: null,
    sortDir: null,    // asc | desc
    loadTimer: null,
    aggLoaded: false,
    pivotOpen: false,
    showPoster: true,
    posterClickOpen: true,
    showDynamic: true,
    selectedIds: new Set(),
    activeDynamicGroup: '1',
    dynamicGroups: ['1'],
    colFilters: {}     // 列筛选值 { format: 'mp4', studio: 'xxx', ... }
};

function scheduleLoadGuaxiaoTable() {
    if (_gxtbl.loadTimer) clearTimeout(_gxtbl.loadTimer);
    _gxtbl.page = 1;
    _gxtbl.loadTimer = setTimeout(function() { loadGuaxiaoTable(false); }, 260);
}

function changeGxTablePage(delta) {
    if (delta === 100) { _gxtbl.page = 1e9; }
    else if (delta === -100) { _gxtbl.page = 1; }
    else { _gxtbl.page = Math.max(1, _gxtbl.page + delta); }
    loadGuaxiaoTable(false);
}

function bindGxTableHeaderSort() {
    var ths = document.querySelectorAll('#gx-spreadsheet-table thead th[data-sort]');
    ths.forEach(function(th) {
        if (th._gx_bound) return;
        th._gx_bound = true;
        th.addEventListener('click', function() {
            var k = th.getAttribute('data-sort');
            if (_gxtbl.sortBy === k) {
                _gxtbl.sortDir = _gxtbl.sortDir === 'asc' ? 'desc' : (_gxtbl.sortDir === 'desc' ? null : 'asc');
                if (!_gxtbl.sortDir) { _gxtbl.sortBy = null; }
            } else {
                _gxtbl.sortBy = k;
                _gxtbl.sortDir = 'asc';
            }
            var all = document.querySelectorAll('#gx-spreadsheet-table thead th');
            all.forEach(function(x) { x.classList.remove('gx-sort-asc', 'gx-sort-desc'); });
            if (_gxtbl.sortBy && _gxtbl.sortDir) {
                th.classList.add(_gxtbl.sortDir === 'asc' ? 'gx-sort-asc' : 'gx-sort-desc');
            }
            _gxtbl.page = 1;
            loadGuaxiaoTable(false);
        });
    });
}

/* ===== 列头下拉筛选 ===== */
var _gxColFilterOpen = null;  // 当前打开的列名

/**
 * 聚合数据字段映射：列名 → aggregates 中的字段名
 */
var _gxColFilterMap = {
    format: 'formats',
    resolution: 'resolutions',
    vcodec: 'vcodecs',
    studio: 'studios',
    code: 'codes',
    actors: 'top_actors'   // 特殊处理：top_actors 是 [{name, count}] 格式
};

/**
 * 切换列头筛选下拉菜单
 */
function toggleGxColFilter(col) {
    // 关闭已打开的下拉
    if (_gxColFilterOpen && _gxColFilterOpen !== col) {
        _closeGxColFilterDropdown();
    }
    if (_gxColFilterOpen === col) {
        _closeGxColFilterDropdown();
        return;
    }
    _openGxColFilterDropdown(col);
}

function _openGxColFilterDropdown(col) {
    var th = document.querySelector('#gx-spreadsheet-table thead th[data-sort="' + col + '"]');
    if (!th) return;
    // 移除旧下拉
    var old = document.getElementById('gx-col-filter-dd');
    if (old) old.remove();

    var agg = _gxtbl.aggregates || {};
    var aggKey = _gxColFilterMap[col];
    var values = [];
    if (aggKey === 'top_actors') {
        (agg.top_actors || []).forEach(function(a) { values.push(a.name); });
    } else {
        values = agg[aggKey] || [];
    }

    var dd = document.createElement('div');
    dd.id = 'gx-col-filter-dd';
    dd.className = 'gx-col-filter-dropdown show';

    // 搜索框
    var search = document.createElement('input');
    search.type = 'text';
    search.className = 'gx-filter-search';
    search.placeholder = '搜索...';
    search.onclick = function(e) { e.stopPropagation(); };
    var currentVal = _gxtbl.colFilters[col] || '';

    // 选项列表
    var listDiv = document.createElement('div');
    listDiv.style.maxHeight = '240px';
    listDiv.style.overflowY = 'auto';

    function renderItems(filter) {
        listDiv.innerHTML = '';
        var filtered = values;
        if (filter) {
            var fl = filter.toLowerCase();
            filtered = values.filter(function(v) { return v.toLowerCase().indexOf(fl) >= 0; });
        }
        filtered.forEach(function(v) {
            var item = document.createElement('div');
            item.className = 'gx-filter-item' + (currentVal === v ? ' selected' : '');
            item.textContent = v;
            item.title = v;
            item.onclick = function(e) {
                e.stopPropagation();
                _gxtbl.colFilters[col] = v;
                _gxtbl.page = 1;
                _closeGxColFilterDropdown();
                _updateGxColFilterIcon(col, true);
                // 同步工具栏下拉
                var tbSelect = document.getElementById('gx-tbl-filter-' + col);
                if (tbSelect) tbSelect.value = v;
                loadGuaxiaoTable(false);
            };
            listDiv.appendChild(item);
        });
        if (filtered.length === 0) {
            listDiv.innerHTML = '<div style="padding:10px;text-align:center;color:var(--text3);font-size:11px;">无匹配项</div>';
        }
    }
    renderItems('');

    search.oninput = function() { renderItems(this.value); };

    // 清除筛选
    var clearDiv = document.createElement('div');
    clearDiv.className = 'gx-filter-clear';
    clearDiv.textContent = currentVal ? '清除筛选 (' + currentVal + ')' : '清除筛选';
    clearDiv.onclick = function(e) {
        e.stopPropagation();
        delete _gxtbl.colFilters[col];
        _gxtbl.page = 1;
        _closeGxColFilterDropdown();
        _updateGxColFilterIcon(col, false);
        var tbSelect = document.getElementById('gx-tbl-filter-' + col);
        if (tbSelect) tbSelect.value = '';
        loadGuaxiaoTable(false);
    };

    dd.appendChild(search);
    dd.appendChild(listDiv);
    dd.appendChild(clearDiv);
    th.appendChild(dd);
    _gxColFilterOpen = col;
    search.focus();

    // 点击外部关闭
    setTimeout(function() {
        document.addEventListener('click', _onDocClickCloseColFilter, true);
    }, 0);
}

function _closeGxColFilterDropdown() {
    var dd = document.getElementById('gx-col-filter-dd');
    if (dd) dd.remove();
    _gxColFilterOpen = null;
    document.removeEventListener('click', _onDocClickCloseColFilter, true);
}

function _onDocClickCloseColFilter(e) {
    if (!e.target.closest('#gx-col-filter-dd') && !e.target.closest('.gx-col-filter')) {
        _closeGxColFilterDropdown();
    }
}

/** 更新筛选图标高亮状态 */
function _updateGxColFilterIcon(col, active) {
    var icon = document.querySelector('.gx-col-filter[data-col="' + col + '"]');
    if (icon) icon.classList.toggle('active', !!active);
}

/** 同步所有列头筛选图标状态 */
function _syncGxColFilterIcons() {
    document.querySelectorAll('.gx-col-filter').forEach(function(el) {
        var col = el.getAttribute('data-col');
        el.classList.toggle('active', !!(_gxtbl.colFilters[col]));
    });
}

function _gxGetQueryParams() {
    var p = {};
    var kw = document.getElementById('gx-tbl-search');
    if (kw && kw.value.trim()) p.q = kw.value.trim();
    // 工具栏筛选（兼容旧版）
    var fmt = document.getElementById('gx-tbl-filter-format');
    if (fmt && fmt.value) p.format = fmt.value;
    var res = document.getElementById('gx-tbl-filter-resolution');
    if (res && res.value) p.resolution = res.value;
    var vc = document.getElementById('gx-tbl-filter-vcodec');
    if (vc && vc.value) p.vcodec = vc.value;
    var yr = document.getElementById('gx-tbl-filter-year');
    if (yr && yr.value) p.year = yr.value;
    // 大小区间（"min-max"，0 表示不限）
    var sz = document.getElementById('gx-tbl-filter-size');
    if (sz && sz.value) {
        var parts = sz.value.split('-');
        var minB = parseInt(parts[0], 10) || 0;
        var maxB = parseInt(parts[1], 10) || 0;
        if (minB > 0) p.min_size_bytes = minB;
        if (maxB > 0) p.max_size_bytes = maxB;
    }
    // 列头下拉筛选（覆盖工具栏同名参数）
    for (var col in _gxtbl.colFilters) {
        if (_gxtbl.colFilters[col]) p[col] = _gxtbl.colFilters[col];
    }
    if (_gxtbl.sortBy) p.sort_by = _gxtbl.sortBy;
    if (_gxtbl.sortDir) p.sort_dir = _gxtbl.sortDir;
    var pp = document.getElementById('gx-tbl-perpage');
    _gxtbl.perPage = pp ? (parseInt(pp.value, 10) || 100) : 100;
    if (_gxtbl.perPage > 0) {
        p.page = _gxtbl.page;
        p.per_page = _gxtbl.perPage;
    }
    return p;
}

function formatBytes(b) {
    if (b == null || b === '' || isNaN(b)) return '-';
    b = Number(b);
    if (b < 1024) return b + ' B';
    if (b < 1024*1024) return (b/1024).toFixed(1) + ' KB';
    if (b < 1024*1024*1024) return (b/1024/1024).toFixed(1) + ' MB';
    return (b/1024/1024/1024).toFixed(2) + ' GB';
}

function formatBitrate(b) {
    if (b == null || b === '') return '-';
    // 后端可能返回字符串如 "4.04 Mbps" 或纯数字
    if (typeof b === 'string') {
        var s = b.trim();
        if (!s) return '-';
        // 已经是带单位的字符串，直接显示
        if (/[a-zA-Z]/.test(s)) return _gxEscapeHTML(s);
        // 纯数字字符串，转数字处理
        var n = Number(s);
        if (isNaN(n)) return _gxEscapeHTML(s);
        b = n;
    }
    if (isNaN(b)) return '-';
    b = Number(b);
    if (b < 1000) return b + ' bps';
    if (b < 1000*1000) return (b/1000).toFixed(1) + ' Kbps';
    return (b/1000/1000).toFixed(2) + ' Mbps';
}

function _gxEscapeHTML(s) {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, function(c) {
        return ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]);
    });
}

function fillGxAggregateSelects(agg) {
    agg = agg || {};
    var fill = function(id, arr, label) {
        var el = document.getElementById(id);
        if (!el) return;
        var prev = el.value;
        el.innerHTML = '<option value="">' + label + '</option>';
        (arr || []).forEach(function(v) {
            if (v == null || v === '') return;
            var opt = document.createElement('option');
            opt.value = v; opt.textContent = v;
            el.appendChild(opt);
        });
        if (prev) {
            for (var i=0; i<el.options.length; i++) {
                if (el.options[i].value === prev) { el.selectedIndex = i; break; }
            }
        }
    };
    fill('gx-tbl-filter-format', agg.formats, '格式(全部)');
    fill('gx-tbl-filter-resolution', agg.resolutions, '分辨率(全部)');
    fill('gx-tbl-filter-vcodec', agg.vcodecs, '编码(全部)');
    fill('gx-tbl-filter-year', agg.years, '年份(全部)');
    _gxtbl.aggLoaded = true;
    _gxtbl.aggregates = agg;   // 缓存供列头下拉使用

    var summary = document.getElementById('gx-tbl-summary');
    if (summary && agg.stats) {
        var s = agg.stats;
        summary.innerHTML =
            '<span>共 <b style="color:var(--text)">' + (s.total_count||0) + '</b> 条</span>' +
            '<span>总大小 <b style="color:var(--text)">' + formatBytes(s.total_size) + '</b></span>' +
            '<span>格式数 <b style="color:var(--text)">' + (s.format_count||0) + '</b></span>' +
            '<span>分辨率数 <b style="color:var(--text)">' + (s.resolution_count||0) + '</b></span>' +
            '<span>编码数 <b style="color:var(--text)">' + (s.vcodec_count||0) + '</b></span>' +
            '<span>厂商数 <b style="color:var(--text)">' + (s.studio_count||0) + '</b></span>' +
            '<span>演员数 <b style="color:var(--text)">' + (s.actor_count||0) + '</b></span>';
    }
}

function loadGuaxiaoTable(forceRefresh) {
    var body = document.getElementById('gx-tbl-body');
    if (!body) return;
    var params = _gxGetQueryParams();
    if (forceRefresh) _gxtbl.aggLoaded = false;

    guaxiaoApi('/api/guaxiao/table/list', {qs: params}).then(function(r) {
        if (!r.success) {
            body.innerHTML = '<tr><td colspan="14" style="padding:24px;text-align:center;color:#c0392b;font-size:13px;">加载失败: ' + _gxEscapeHTML(r.error||'未知错误') + '</td></tr>';
            return;
        }
        var rows = r.rows || [];
        var total = r.total || 0;

        if (!_gxtbl.aggLoaded && r.aggregates) fillGxAggregateSelects(r.aggregates);

        // 修正页码越界
        if (_gxtbl.perPage > 0) {
            var totalPages = Math.max(1, Math.ceil(total / _gxtbl.perPage));
            if (_gxtbl.page > totalPages) _gxtbl.page = totalPages;
        }
        // 渲染表格
        if (rows.length === 0) {
            body.innerHTML = '<tr><td colspan="14" style="padding:32px;text-align:center;color:var(--text3);font-size:13px;">暂无数据</td></tr>';
        } else {
            var startIdx = _gxtbl.perPage > 0 ? (_gxtbl.page-1)*_gxtbl.perPage : 0;
            var html = '';
            var dynCache = Date.now();
            rows.forEach(function(rw, i) {
                var posterHTML = '';
                if (_gxtbl.showPoster) {
                    // 优先本地海报路由（与点击预览同源、稳定可达）；远程 CDN poster_url 仅作回退。
                    // 直接用远程 CDN 时，外链不可达/防盗链会让整格空白（现象：海报格为空，点击却能显示）。
                    var localPosterUrl = '/api/guaxiao/poster/' + encodeURIComponent(rw.id || '');
                    var remotePosterUrl = rw.poster || '';
                    posterHTML = '<img src="' + _gxEscapeHTML(localPosterUrl) + '" class="gx-poster-thumb" alt="海报"' +
                        ' data-local="' + _gxEscapeHTML(localPosterUrl) + '"' +
                        ' data-remote="' + _gxEscapeHTML(remotePosterUrl) + '"' +
                        ' data-vid="' + _gxEscapeHTML(rw.id || '') + '"' +
                        ' onerror="_gxPosterFallback(this)">';
                } else {
                    posterHTML = '<span style="color:var(--text3);font-size:11px;">隐藏</span>';
                }
                var dynamicHTML = '';
                if (_gxtbl.showDynamic) {
                    // 按激活组构造动态图 URL；group=1 时不带 group 参数。
                    // 命中则显示缩略图，404 时通过 onerror 回退为「生成」按钮。
                    var dynBase = '/api/guaxiao/dynamic/' + encodeURIComponent(rw.id || '');
                    var dynUrl = _gxtbl.activeDynamicGroup === '1'
                        ? dynBase + '?v=' + dynCache
                        : dynBase + '?group=' + encodeURIComponent(_gxtbl.activeDynamicGroup) + '&v=' + dynCache;
                    dynamicHTML = '<img src="' + _gxEscapeHTML(dynUrl) + '" class="gx-dynamic-thumb" alt="动态图" data-vid="' + _gxEscapeHTML(rw.id || '') + '" onerror="this.onerror=null;this.remove();var s=document.createElement(\'span\');s.className=\'gx-dynamic-gen\';s.textContent=\'生成\';this.parentElement.appendChild(s);">';
                } else {
                    dynamicHTML = '<span style="color:var(--text3);font-size:11px;">隐藏</span>';
                }
                var code = rw.code ? _gxEscapeHTML(rw.code) : '<span style="color:var(--text3)">-</span>';
                var studio = rw.studio ? _gxEscapeHTML(rw.studio) : '<span style="color:var(--text3)">-</span>';
                // 年份/时间（YYYY.M.D）：来自元数据，可为「未知」
                var year = rw.year ? _gxEscapeHTML(rw.year) : '<span style="color:var(--text3)">-</span>';
                var actors = '';
                if (rw.actors) {
                    if (typeof rw.actors === 'string') {
                        actors = _gxEscapeHTML(rw.actors);
                    } else if (Array.isArray(rw.actors) && rw.actors.length) {
                        actors = rw.actors.map(_gxEscapeHTML).join('、');
                    }
                }
                if (!actors) actors = '<span style="color:var(--text3)">-</span>';
                var res = rw.resolution ? _gxEscapeHTML(rw.resolution) : '<span style="color:var(--text3)">-</span>';
                var vcodec = rw.vcodec ? _gxEscapeHTML(rw.vcodec) : '<span style="color:var(--text3)">-</span>';
                var fmt = rw.format ? _gxEscapeHTML(rw.format.toUpperCase()) : '<span style="color:var(--text3)">-</span>';
                html +=
                    '<tr class="gx-data-row" data-vid="' + _gxEscapeHTML(rw.id || '') + '" data-path="' + _gxEscapeHTML(rw.path || rw.name || '') + '" data-format="' + _gxEscapeHTML(rw.format || '') + '" data-resolution="' + _gxEscapeHTML(rw.resolution || '') + '" title="点击进入刮削编辑">' +
                    '<td class="gx-cell-index"><input type="checkbox" class="gx-row-cb" data-vid="' + _gxEscapeHTML(rw.id || '') + '" onclick="event.stopPropagation()" onchange="gxOnRowCheck(this)" title="勾选该视频" style="vertical-align:middle;margin-right:4px;cursor:pointer">' + (startIdx + i + 1) + '</td>' +
                    '<td title="' + _gxEscapeHTML(rw.title||'') + '">' + _gxEscapeHTML(rw.title||'(未命名)') + '</td>' +
                    '<td title="' + _gxEscapeHTML(rw.name||'') + '">' + _gxEscapeHTML(rw.name||'') + '</td>' +
                    '<td>' + fmt + '</td>' +
                    '<td style="font-family:ui-monospace,Consolas,monospace;text-align:right">' + formatBitrate(rw.bitrate) + '</td>' +
                    '<td style="font-family:ui-monospace,Consolas,monospace;text-align:right">' + formatBytes(rw.size_bytes) + '</td>' +
                    '<td>' + res + '</td>' +
                    '<td style="text-align:center" class="gx-poster-cell">' + posterHTML + '</td>' +
                    '<td style="text-align:center" class="gx-dynamic-cell">' + dynamicHTML + '</td>' +
                    '<td title="' + actors.replace(/<[^>]+>/g,'') + '">' + actors + '</td>' +
                    '<td>' + studio + '</td>' +
                    '<td style="font-family:ui-monospace,Consolas,monospace">' + code + '</td>' +
                    '<td style="font-family:ui-monospace,Consolas,monospace;text-align:center">' + year + '</td>' +
                    '<td>' + vcodec + '</td>' +
                    '</tr>';
            });
            body.innerHTML = html;
            _gxBindRowClicks();
            _gxSyncRowCheckboxes();
            _syncGxColFilterIcons();
        }
        // 分页
        var pageInfo = document.getElementById('gx-tbl-pageinfo');
        var pageCur = document.getElementById('gx-tbl-pagecur');
        var from = 0, to = 0, tp = 1;
        if (_gxtbl.perPage > 0 && total > 0) {
            from = (_gxtbl.page - 1) * _gxtbl.perPage + 1;
            to = Math.min(total, _gxtbl.page * _gxtbl.perPage);
            tp = Math.ceil(total / _gxtbl.perPage) || 1;
        } else if (total > 0) {
            from = 1; to = total; tp = 1;
        }
        if (pageInfo) pageInfo.textContent = '第 ' + from + '-' + to + ' 条，共 ' + total + ' 条';
        if (pageCur) pageCur.textContent = _gxtbl.page + ' / ' + tp;
    }).catch(function(e) {
        body.innerHTML = '<tr><td colspan="14" style="padding:24px;text-align:center;color:#c0392b;font-size:13px;">加载失败: ' + _gxEscapeHTML(e.message||'请求异常') + '</td></tr>';
    });
}

/* 海报缩略图逐级回退：本地海报路由 → 远程 CDN poster_url → 占位「-」。
 * 部分条目只有远程 CDN 海报（不可达/防盗链）会导致整格空白，故本地优先。 */
window._gxPosterFallback = function (img) {
    if (!img) return;
    var tried = (img.getAttribute('data-tried') || '').split('|');
    var cands = [img.getAttribute('data-local') || '', img.getAttribute('data-remote') || ''];
    for (var i = 0; i < cands.length; i++) {
        var c = cands[i];
        if (!c || tried.indexOf(c) !== -1 || img.getAttribute('src') === c) continue;
        tried.push(c);
        img.setAttribute('data-tried', tried.join('|'));
        img.setAttribute('src', c);
        return;
    }
    img.onerror = null;
    img.style.display = 'none';
    var s = document.createElement('span');
    s.style.cssText = 'color:var(--text3);font-size:11px';
    s.textContent = '-';
    if (img.parentElement) img.parentElement.appendChild(s);
};

/* ===== 行点击 → 跳转到刮削编辑器 ===== */
function _gxBindRowClicks() {
    var body = document.getElementById('gx-tbl-body');
    if (!body) return;
    body.querySelectorAll('tr.gx-data-row').forEach(function(tr) {
        if (tr._gx_bound) return;
        tr._gx_bound = true;
        tr.addEventListener('click', function(e) {
            // 点击海报单元格时打开大图预览（不触发行跳转）
            var posterCell = e.target.closest('td.gx-poster-cell');
            if (posterCell) {
                e.stopPropagation();
                if (_gxtbl.posterClickOpen) {
                    var img = posterCell.querySelector('img.gx-poster-thumb');
                    var vid = img ? img.getAttribute('data-vid') : tr.getAttribute('data-vid');
                    // 预览与格子同源：本地失败回退到远程后，点击也打开同一张图
                    if (vid) window._gxShowPosterByVid(vid, img ? (img.getAttribute('src') || '') : '');
                }
                return;
            }
            // 点击动态图单元格：有图则预览，无图则单独生成
            var dynCell = e.target.closest('td.gx-dynamic-cell');
            if (dynCell) {
                e.stopPropagation();
                if (!_gxtbl.showDynamic) return;
                var dvid = tr.getAttribute('data-vid');
                var dimg = dynCell.querySelector('img.gx-dynamic-thumb');
                if (dimg) {
                    window._gxShowDynamicByVid(dvid);
                } else if (dvid) {
                    generateDynamicForVideo(dvid, _gxtbl.activeDynamicGroup);
                }
                return;
            }
            var vid = tr.getAttribute('data-vid');
            if (vid && typeof loadGuaxiaoVideo === 'function') {
                if (typeof switchGuaxiaoSubtab === 'function') {
                    switchGuaxiaoSubtab('workspace');
                }
                loadGuaxiaoVideo(vid);
            }
        });
    });
}

/* ===== 海报表头下拉菜单 ===== */
window._gxTogglePosterMenu = function(evt) {
    if (!evt) return;
    evt.stopPropagation();
    evt.preventDefault();

    // 菜单项点击：在 header 层直接处理，防止事件被 stopPropagation 截断
    var target = evt.target;
    if (target && target.closest) {
        var menuItem = target.closest('#gx-poster-menu > div');
        if (menuItem) {
            var action = menuItem.getAttribute('data-action');
            var menu = document.getElementById('gx-poster-menu');
            if (action === 'toggle') {
                _gxtbl.showPoster = !_gxtbl.showPoster;
                if (menu) menu.classList.remove('show');
                loadGuaxiaoTable(false);
                return;
            } else if (action === 'open-all') {
                _gxtbl.posterClickOpen = !_gxtbl.posterClickOpen;
                if (menu) menu.classList.remove('show');
                return;
            }
        }
    }

    var menu = document.getElementById('gx-poster-menu');
    if (!menu) return;
    menu.classList.toggle('show');

    var toggle = document.getElementById('gx-poster-menu-toggle');
    var openAll = document.getElementById('gx-poster-menu-open');
    if (toggle) {
        toggle.textContent = _gxtbl.showPoster ? '✓ 显示海报缩略图' : '显示海报缩略图';
        if (_gxtbl.showPoster) toggle.classList.add('checked'); else toggle.classList.remove('checked');
    }
    if (openAll) {
        openAll.textContent = _gxtbl.posterClickOpen ? '✓ 点击海报打开大图' : '点击海报打开大图';
        if (_gxtbl.posterClickOpen) openAll.classList.add('checked'); else openAll.classList.remove('checked');
    }
};

// 点击外部关闭菜单
document.addEventListener('click', function(e) {
    var menu = document.getElementById('gx-poster-menu');
    if (!menu || !menu.classList.contains('show')) return;
    var header = document.querySelector('.gx-poster-header');
    if (header && !header.contains(e.target)) {
        menu.classList.remove('show');
    }
});

window._gxShowPoster = function(relPath) {
    if (!relPath) return;
    var url = relPath;
    var w = window.open('', '_blank', 'width=800,height=900');
    if (w) {
        w.document.write('<!doctype html><html><head><meta charset="utf-8"><title>海报预览</title></head><body style="margin:0;background:#111;display:flex;align-items:center;justify-content:center;min-height:100vh;"><img src="'+url+'" style="max-width:96vw;max-height:96vh;box-shadow:0 4px 30px rgba(0,0,0,0.6)"></body></html>');
    }
};

window._gxShowPosterByVid = function(vidId, shownUrl) {
    if (!vidId) return;
    // 优先沿用格子当前显示的图（本地路由失败并回退到远程时保持一致），否则用本地路由
    var url = shownUrl || ('/api/guaxiao/poster/' + encodeURIComponent(vidId));
    var w = window.open('', '_blank', 'width=800,height=900');
    if (w) {
        w.document.write('<!doctype html><html><head><meta charset="utf-8"><title>海报预览</title></head><body style="margin:0;background:#111;display:flex;align-items:center;justify-content:center;min-height:100vh;"><img src="'+url+'" style="max-width:96vw;max-height:96vh;box-shadow:0 4px 30px rgba(0,0,0,0.6)"></body></html>');
    }
};

function toggleGuaxiaoPivotPanel() {
    var panel = document.getElementById('gx-pivot-panel');
    var btn = document.getElementById('gx-tbl-toggle-pivot');
    _gxtbl.pivotOpen = !_gxtbl.pivotOpen;
    if (_gxtbl.pivotOpen) {
        panel.style.width = '340px';
        if (btn) btn.classList.remove('btn-secondary'), btn.classList.add('btn-primary');
        loadGuaxiaoPivot();
    } else {
        panel.style.width = '0';
        if (btn) btn.classList.remove('btn-primary'), btn.classList.add('btn-secondary');
    }
}

function loadGuaxiaoPivot() {
    var dim = document.getElementById('gx-pivot-dim');
    if (!dim) return;
    var content = document.getElementById('gx-pivot-content');
    if (content) content.innerHTML = '<div style="padding:20px;color:var(--text3);font-size:12px;text-align:center;">加载中...</div>';
    var params = _gxGetQueryParams();
    delete params.page; delete params.per_page;
    params.dimension = dim.value;
    guaxiaoApi('/api/guaxiao/table/pivot', {qs: params}).then(function(r) {
        if (!r.success) {
            if (content) content.innerHTML = '<div style="padding:20px;color:#c0392b;font-size:12px;text-align:center;">加载失败: ' + _gxEscapeHTML(r.error||'未知') + '</div>';
            return;
        }
        var items = r.groups || [];
        var max = 0;
        items.forEach(function(x) { if (x.count > max) max = x.count; });
        var total = r.total_count || 0;
        var html = '<div style="padding:6px 8px 10px;font-size:11px;color:var(--text3);border-bottom:1px solid var(--border);margin-bottom:4px;">共 ' + items.length + ' 组 / ' + total + ' 条记录</div>';
        if (items.length === 0) {
            html += '<div style="padding:20px;color:var(--text3);text-align:center;">无数据</div>';
        } else {
            items.forEach(function(x) {
                var key = (x.key == null || x.key === '') ? '(空)' : String(x.key);
                var ratio = max ? Math.round(x.count / max * 100) : 0;
                var sizeInfo = x.total_size ? (' · ' + formatBytes(x.total_size)) : '';
                html += '<div class="gx-pivot-row" title="' + _gxEscapeHTML(key) + '">' +
                    '<div class="gx-k">' + _gxEscapeHTML(key) + '</div>' +
                    '<div class="gx-bar"><div style="width:' + ratio + '%"></div></div>' +
                    '<div class="gx-count">' + x.count + '</div>' +
                    '</div>' +
                    '<div style="padding:0 8px 6px;font-size:10px;color:var(--text3);">' +
                    Math.round(x.count / Math.max(1,total) * 1000)/10 + '%' + sizeInfo +
                    '</div>';
            });
        }
        if (content) content.innerHTML = html;
    }).catch(function(e) {
        if (content) content.innerHTML = '<div style="padding:20px;color:#c0392b;font-size:12px;text-align:center;">加载失败: ' + _gxEscapeHTML(e.message||'请求异常') + '</div>';
    });
}

function exportGuaxiaoTable(type) {
    var params = _gxGetQueryParams();
    delete params.page; delete params.per_page;
    var endpoint = type === 'xlsx' ? '/api/guaxiao/table/export_xlsx' : '/api/guaxiao/table/export_csv';
    var qs = Object.keys(params).map(function(k) {
        return encodeURIComponent(k) + '=' + encodeURIComponent(params[k]);
    }).join('&');
    var url = endpoint + (qs ? ('?' + qs) : '');
    // 带认证
    var token = (typeof localStorage !== 'undefined') ? (localStorage.getItem('token') || '') : '';
    var xhr = new XMLHttpRequest();
    xhr.open('GET', url, true);
    xhr.responseType = 'blob';
    if (token) xhr.setRequestHeader('Authorization', 'Bearer ' + token);
    xhr.onload = function() {
        if (xhr.status !== 200) {
            showToast('导出失败: HTTP ' + xhr.status, 'error');
            return;
        }
        var blob = xhr.response;
        var disp = xhr.getResponseHeader('Content-Disposition') || '';
        var fn = 'guaxiao_table.csv';
        if (type === 'xlsx') fn = 'guaxiao_table.xlsx';
        var m = /filename=(.+)$/.exec(disp);
        if (m) fn = decodeURIComponent(m[1]).replace(/^"|"$/g,'');
        var a = document.createElement('a');
        var href = window.URL.createObjectURL(blob);
        a.href = href; a.download = fn;
        document.body.appendChild(a); a.click();
        setTimeout(function() {
            document.body.removeChild(a);
            window.URL.revokeObjectURL(href);
        }, 400);
        showToast('已导出 ' + fn);
    };
    xhr.onerror = function() { showToast('导出失败: 网络异常', 'error'); };
    xhr.send();
}

/* ===== 数据表行勾选（用于批量生成 / 导出） ===== */
function gxOnRowCheck(cb) {
    var vid = cb.getAttribute('data-vid');
    if (!vid) return;
    if (cb.checked) _gxtbl.selectedIds.add(vid);
    else _gxtbl.selectedIds.delete(vid);
    _gxSyncSelectAllCb();
}

function gxToggleSelectAll(checked) {
    var cbs = document.querySelectorAll('#gx-tbl-body .gx-row-cb');
    cbs.forEach(function(cb) {
        cb.checked = checked;
        var vid = cb.getAttribute('data-vid');
        if (!vid) return;
        if (checked) _gxtbl.selectedIds.add(vid);
        else _gxtbl.selectedIds.delete(vid);
    });
}

function gxGetSelectedIds() {
    return Array.from(_gxtbl.selectedIds);
}

/* ===== 全选「当前筛选结果」（跨页）=====
 * 只勾选 id，不依赖当前页 DOM；data-path 由删除时按 id 向后端解析，
 * 因此跨页选中也能删除（不像批量转码那样需要翻页取路径）。 */
function gxSelectAllFiltered() {
    guaxiaoApi('/api/guaxiao/table/list', {qs: _gxGetQueryParams()}).then(function(r) {
        if (!r.success) { showToast(r.error || '获取筛选结果失败', 'error'); return; }
        var rows = r.rows || [];
        if (rows.length === 0) { showToast('当前筛选条件下没有视频', 'error'); return; }
        _gxtbl.selectedIds = new Set(rows.map(function(x) { return x.id; }));
        _gxSyncRowCheckboxes();
        showToast('已勾选当前筛选结果的 ' + rows.length + ' 个视频');
    }).catch(function(e) { showToast(e.message, 'error'); });
}

/* ===== 批量删除视频（原文件 + 元数据目录 + 视频页移除）===== */
function gxBatchDelete() {
    var ids = gxGetSelectedIds();
    if (ids.length === 0) {
        showToast('请先勾选要删除的视频（可用「全选筛选结果」跨页勾选）', 'error');
        return;
    }
    // 先取预览明细，让用户在确认框里看到「到底会删什么」
    guaxiaoApi('/api/guaxiao/delete_preview', {method: 'POST', body: {vid_ids: ids}})
    .then(function(pv) {
        if (!pv.success) { showToast(pv.error || '预览失败', 'error'); return; }
        var items = pv.items || [];
        var fileFound = pv.file_count || 0;
        var miss = ids.length - fileFound;
        var lines = items.slice(0, 8).map(function(it) {
            return '  · ' + (it.name || it.vid_id) + '  [' +
                (it.file ? formatBytes(it.file.size) : '原文件不可定位') +
                ' / ' + (it.dirs ? it.dirs.length : 0) + ' 个元数据目录]';
        });
        var msg = '即将删除 ' + ids.length + ' 个视频：\n' + lines.join('\n');
        if (items.length > 8) msg += '\n  · …另有 ' + (items.length - 8) + ' 个';
        msg += '\n\n共释放约 ' + formatBytes(pv.total_bytes) +
               '，其中元数据目录 ' + (pv.dir_count || 0) + ' 个。';
        if (miss > 0) msg += '\n注意：' + miss + ' 个视频未定位到原文件（存储根离线或文件已移走），将只清理元数据。';
        msg += '\n\n原文件会先移入回收站（可从回收站恢复），元数据目录直接删除。确定继续？';
        if (!confirm(msg)) return;

        // 二次确认：原文件不可恢复风险提示
        var withFiles = ids.length > 0 && fileFound > 0;
        if (withFiles && !confirm('再次确认：将删除 ' + fileFound + ' 个视频原文件（移入回收站）并从视频页移除。\n是否执行？')) {
            return;
        }

        showToast('正在删除 ' + ids.length + ' 个视频...');
        guaxiaoApi('/api/guaxiao/batch_delete', {
            method: 'POST',
            body: {vid_ids: ids, delete_files: true}
        }).then(function(r) {
            if (!r.success) { showToast(r.error || '删除失败', 'error'); return; }
            var extra = '';
            if (r.files_skipped && r.files_skipped.length) {
                extra = '，' + r.files_skipped.length + ' 个原文件未删除（存储根离线或文件缺失）';
            }
            if (r.errors && r.errors.length) {
                extra += '，' + r.errors.length + ' 项失败';
            }
            showToast((r.message || '删除完成') + extra);
            _gxtbl.selectedIds.clear();
            var allCb = document.getElementById('gx-select-all-cb');
            if (allCb) allCb.checked = false;
            loadGuaxiaoTable(true);
            if (typeof loadGuaxiaoList === 'function') {
                try { loadGuaxiaoList(currentGuaxiaoMode || 'scraped'); } catch (e) { /* 列表未初始化时忽略 */ }
            }
        }).catch(function(e) { showToast(e.message, 'error'); });
    }).catch(function(e) { showToast(e.message, 'error'); });
}

/* ===== 批量转码：收集选中视频路径，跳转到转码对话框 ===== */
function gxBatchToTranscode() {
    var ids = gxGetSelectedIds();
    if (ids.length === 0) {
        if (typeof showToast === 'function') showToast('请先勾选要转码的视频', 'error');
        return;
    }
    // 从当前页表格行中收集 path；selectedIds 可能跨页，仅当前页可见行有 data-path
    var rows = document.querySelectorAll('#gx-tbl-body tr.gx-data-row');
    var files = [];
    var missing = 0;
    rows.forEach(function(tr) {
        var vid = tr.getAttribute('data-vid');
        if (!vid || !_gxtbl.selectedIds.has(vid)) return;
        var path = tr.getAttribute('data-path') || '';
        if (!path) { missing++; return; }
        // 取文件名展示
        var dispName = path.split('/').pop().split('\\').pop();
        files.push({
            path: path,
            name: dispName,
            format: tr.getAttribute('data-format') || '',
            resolution: tr.getAttribute('data-resolution') || ''
        });
    });

    if (files.length === 0) {
        if (typeof showToast === 'function') {
            showToast('选中视频不在当前页，无法获取路径。请翻到对应页再操作', 'error');
        }
        return;
    }

    var msg = '将把当前页勾选的 ' + files.length + ' 个视频加入转码任务';
    if (missing > 0) msg += '（' + missing + ' 个无路径已跳过）';
    if (ids.length > files.length) msg += '。\n注意：跨页选中的视频需翻页后再次操作';
    msg += '。是否继续？';
    if (!confirm(msg)) return;

    // 切换到转码任务 tab
    if (typeof switchSettingTab === 'function') {
        switchSettingTab('transcode-jobs');
    }
    // 打开转码对话框并预填文件
    setTimeout(function() {
        if (typeof openTranscodeDialog === 'function') {
            openTranscodeDialog(files);
        }
    }, 200);
}

// 渲染后同步当前页 checkbox 状态与表头全选状态
function _gxSyncRowCheckboxes() {
    var cbs = document.querySelectorAll('#gx-tbl-body .gx-row-cb');
    cbs.forEach(function(cb) {
        var vid = cb.getAttribute('data-vid');
        if (vid && _gxtbl.selectedIds.has(vid)) cb.checked = true;
    });
    _gxSyncSelectAllCb();
}

function _gxSyncSelectAllCb() {
    var allCb = document.getElementById('gx-select-all-cb');
    if (!allCb) return;
    var cbs = document.querySelectorAll('#gx-tbl-body .gx-row-cb');
    if (cbs.length === 0) { allCb.checked = false; return; }
    allCb.checked = Array.prototype.every.call(cbs, function(cb) { return cb.checked; });
}

// ===== 全局命名空间 =====
// 所有函数已通过全局 function 声明暴露（无 IIFE 封装），HTML onclick 可直接调用
// 这里建立 PcloudGuaxiao 命名空间供未来引用
window.PcloudGuaxiao = {
    showGuaxiaoList: showGuaxiaoList,
    closeGuaxiaoListModal: closeGuaxiaoListModal,
    filterGuaxiaoList: filterGuaxiaoList,
    saveGuaxiao: saveGuaxiao,
    generateGuaxiaoPoster: generateGuaxiaoPoster,
    switchGuaxiaoSubtab: switchGuaxiaoSubtab,
    loadGuaxiaoPrompts: loadGuaxiaoPrompts,
    savePromptMemory: savePromptMemory,
    checkMissingVideos: checkMissingVideos,
    selectAllMissing: selectAllMissing,
    deleteMissingVideos: deleteMissingVideos,
    restoreManualToUnscraped: restoreManualToUnscraped,
    toggleSelectAllManual: toggleSelectAllManual,
    onManualItemCheck: onManualItemCheck,
    scheduleLoadGuaxiaoTable: scheduleLoadGuaxiaoTable,
    changeGxTablePage: changeGxTablePage,
    loadGuaxiaoTable: loadGuaxiaoTable,
    exportGuaxiaoTable: exportGuaxiaoTable,
    gxOnRowCheck: gxOnRowCheck,
    gxToggleSelectAll: gxToggleSelectAll,
    gxBatchToTranscode: gxBatchToTranscode,
    gxBatchDelete: gxBatchDelete,
    gxSelectAllFiltered: gxSelectAllFiltered,
    gxGetSelectedIds: gxGetSelectedIds,
    toggleGuaxiaoPivotPanel: toggleGuaxiaoPivotPanel,
    loadGuaxiaoPivot: loadGuaxiaoPivot,
    exportGuaxiaoMetadata: exportGuaxiaoMetadata,
    loadGuaxiaoSites: loadGuaxiaoSites,
    saveGuaxiaoSites: saveGuaxiaoSites,
    toggleGuaxiaoSite: toggleGuaxiaoSite,
    toggleTranslate: toggleTranslate,
    addActorImageRow: addActorImageRow,
    shortenVideoFilename: shortenVideoFilename,
    copyOriginalVideoName: copyOriginalVideoName,
    deleteGuaxiaoVideo: deleteGuaxiaoVideo,
    rescrapeAllVideos: rescrapeAllVideos,
    openPosterSearchModal: typeof openPosterSearchModal !== 'undefined' ? openPosterSearchModal : null,
    closePosterSearchModal: typeof closePosterSearchModal !== 'undefined' ? closePosterSearchModal : null,
    doSearchPoster: typeof doSearchPoster !== 'undefined' ? doSearchPoster : null,
    downloadOnlinePoster: typeof downloadOnlinePoster !== 'undefined' ? downloadOnlinePoster : null,
    autoscrapeGuaxiao: typeof autoscrapeGuaxiao !== 'undefined' ? autoscrapeGuaxiao : null,
    openDynamicBatchModal: openDynamicBatchModal,
    closeDynamicBatchModal: closeDynamicBatchModal,
    confirmBatchGenerateDynamic: confirmBatchGenerateDynamic,
    switchDynamicGroup: switchDynamicGroup,
    addDynamicGroup: addDynamicGroup,
    deleteDynamicGroup: deleteDynamicGroup,
    openExportModal: typeof openExportModal !== 'undefined' ? openExportModal : null
};
