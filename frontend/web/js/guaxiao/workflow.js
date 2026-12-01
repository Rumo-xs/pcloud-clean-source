/**
 * guaxiao/workflow.js - 刮削工作流（工作区渲染/主演图片/翻译/保存/文件名缩短等）
 * 拆分自原 guaxiao.js，保持全局函数作用域供 HTML onclick 直接调用
 */

function renderGuaxiaoWorkspace(video) {
    var ws = document.getElementById('guaxiao-workspace');
    if (!ws) return;
    
    var cleanedTitle = cleanVideoName(video.title || video.name || '');
    
    ws.innerHTML = `
        <div class="guaxiao-editor">
          <div class="guaxiao-poster-col">
            <div class="guaxiao-poster-label">海报/缩略图</div>
            <div class="guaxiao-poster-box" id="guaxiao-poster-box" onclick="generateGuaxiaoPoster()" title="点击生成海报">
              ${video.poster ? '<img src="' + video.poster + '" class="guaxiao-poster-img" id="guaxiao-poster-img">' : '<span class="guaxiao-poster-empty" id="guaxiao-poster-text">点击生成海报</span>'}
            </div>
            <div class="guaxiao-poster-hint" id="guaxiao-poster-hint">点击海报生成 / 联网载入</div>
            <div class="guaxiao-poster-actions">
              <button class="btn btn-sm btn-ghost" onclick="generateGuaxiaoPoster()" title="截取第1帧"><img src="/icons/ic_image.svg" alt="" class="icon-sm"> 截帧</button>
              <button class="btn btn-sm btn-ghost" onclick="openPosterSearchModal()" title="联网搜索"><img src="/icons/ic_globe.svg" alt="" class="icon-sm"> 联网</button>
              <button class="btn btn-sm btn-primary" onclick="autoscrapeGuaxiao()" title="自动刮削获取元数据"><img src="/icons/ic_search.svg" alt="" class="icon-sm"> 自动刮削</button>
            </div>
          </div>
          <div class="guaxiao-info-col">
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-name">媒体编号</div>
              </div>
              <div class="setting-control">
                <input type="text" id="guaxiao-code" value="${escapeHtml(video.code || '')}" style="width:160px" placeholder="如 DLDSS-494">
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-name">年份/时间</div>
                <div class="setting-desc" style="font-size:11px">文件名含日期时自动识别，格式 YYYY.M.D</div>
              </div>
              <div class="setting-control">
                <input type="text" id="guaxiao-year" value="${escapeHtml(video.year || '')}" style="width:160px" placeholder="如 2026.5.13">
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-name">视频名</div>
              </div>
              <div class="setting-control" style="display:flex;gap:8px;align-items:center">
                <input type="text" id="guaxiao-title" value="${escapeHtml(cleanedTitle)}" style="flex:1" oninput="cleanVideoNameInput(this)">
                <button class="btn btn-sm btn-ghost translate-btn" data-field="title" onclick="toggleTranslate(this, 'title')" title="标记为需要翻译"><img src="/icons/ic_globe.svg" alt="" class="icon-sm"> 译</button>
                <select class="translate-prompt-select" data-field="title" style="padding:2px 4px;border:1px solid var(--border);border-radius:4px;background:var(--glass);color:var(--text);font-size:11px;max-width:120px" title="选择提示词预设" onchange="savePromptMemory(this)"></select>
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-name">文件名</div>
              </div>
              <div class="setting-control">
                <input type="text" id="guaxiao-name" value="${escapeHtml(video.name || '')}" style="width:100%;color:var(--text3)" readonly>
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-name">作者</div>
              </div>
              <div class="setting-control">
                <input type="text" id="guaxiao-author" value="${escapeHtml(video.author || '')}" style="width:100%">
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-name">演员</div>
              </div>
              <div class="setting-control">
                <input type="text" id="guaxiao-actors" value="${escapeHtml(video.actors || '')}" style="width:100%">
              </div>
            </div>
            <div class="setting-row" style="align-items:flex-start">
              <div class="setting-info" style="margin-top:8px">
                <div class="setting-name">主演图片</div>
                <div class="setting-desc" style="font-size:11px">每个主演对应一张图片</div>
              </div>
              <div class="setting-control" style="flex:1">
                <div id="guaxiao-actor-images-list" style="display:flex;flex-direction:column;gap:8px;margin-bottom:8px"></div>
                <button class="btn btn-sm btn-ghost" onclick="addActorImageRow()"><img src="/icons/ic_plus.svg" alt="" class="icon-sm"> 添加主演</button>
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-name">标签</div>
              </div>
              <div class="setting-control" style="display:flex;gap:8px;align-items:center">
                <input type="text" id="guaxiao-tags" value="${escapeHtml((video.tags || []).join(', '))}" style="flex:1" placeholder="多个标签用逗号分隔，如：高清,中字,剧情">
                <button class="btn btn-sm btn-ghost translate-btn" data-field="tags" onclick="toggleTranslate(this, 'tags')" title="标记为需要翻译"><img src="/icons/ic_globe.svg" alt="" class="icon-sm"> 译</button>
                <select class="translate-prompt-select" data-field="tags" style="padding:2px 4px;border:1px solid var(--border);border-radius:4px;background:var(--glass);color:var(--text);font-size:11px;max-width:120px" title="选择提示词预设" onchange="savePromptMemory(this)"></select>
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-name">时长</div>
              </div>
              <div class="setting-control">
                <input type="text" id="guaxiao-duration" value="${escapeHtml(video.duration || '')}" style="width:140px">
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-name">大小</div>
              </div>
              <div class="setting-control">
                <input type="text" id="guaxiao-size" value="${escapeHtml(video.size || '')}" style="width:140px">
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-name">帧率</div>
              </div>
              <div class="setting-control">
                <input type="text" id="guaxiao-fps" value="${escapeHtml(video.fps || '')}" style="width:100px">
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-name">格式</div>
              </div>
              <div class="setting-control">
                <input type="text" id="guaxiao-format" value="${escapeHtml(video.format || '')}" style="width:100px">
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-name">分辨率</div>
              </div>
              <div class="setting-control">
                <input type="text" id="guaxiao-resolution" value="${escapeHtml(video.resolution || '')}" style="width:120px">
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-name">码率</div>
              </div>
              <div class="setting-control">
                <input type="text" id="guaxiao-bitrate" value="${escapeHtml(video.bitrate || '')}" style="width:140px">
              </div>
            </div>
            <div class="setting-row">
              <div class="setting-info">
                <div class="setting-name">序号</div>
              </div>
              <div class="setting-control">
                <input type="text" id="guaxiao-index" value="${escapeHtml(video.index || '')}" style="width:100px">
              </div>
            </div>
            <div class="setting-row" style="align-items:flex-start">
              <div class="setting-info" style="margin-top:8px">
                <div class="setting-name">内容简介</div>
              </div>
              <div class="setting-control" style="flex:1">
                <div style="display:flex;gap:8px;align-items:flex-start">
                  <textarea id="guaxiao-description" style="flex:1;min-height:80px;background:var(--glass);border:1px solid var(--border);border-radius:8px;padding:8px;color:var(--text);font-size:13px;resize:vertical">${escapeHtml(video.description || '')}</textarea>
                  <div style="display:flex;flex-direction:column;gap:4px;flex-shrink:0">
                    <button class="btn btn-sm btn-ghost translate-btn" data-field="description" onclick="toggleTranslate(this, 'description')" title="标记为需要翻译"><img src="/icons/ic_globe.svg" alt="" class="icon-sm"> 译</button>
                    <select class="translate-prompt-select" data-field="description" style="padding:2px 4px;border:1px solid var(--border);border-radius:4px;background:var(--glass);color:var(--text);font-size:11px;max-width:120px" title="选择提示词预设" onchange="savePromptMemory(this)"></select>
                  </div>
                </div>
              </div>
            </div>
            <div class="guaxiao-actions">
              <button class="btn btn-primary" onclick="saveGuaxiao()"><img src="/icons/ic_download.svg" alt="" class="icon-sm"> 保存</button>
            </div>
          </div>
        </div>
    `;
    
    if (video.poster) {
        currentPosterUrl = video.poster;
    }

    // 初始化主演图片列表
    var actorImages = video.actor_images || [];
    var listEl = document.getElementById('guaxiao-actor-images-list');
    if (listEl) {
        listEl.innerHTML = '';
        if (actorImages.length === 0) {
            addActorImageRow();
        } else {
            actorImages.forEach(function(item) {
                addActorImageRow(item.name || '', item.image || '');
            });
        }
    }

    // 加载翻译提示词预设列表
    loadGuaxiaoPrompts();
}

// ===== 主演图片：动态行管理 =====
function addActorImageRow(name, image, imagesList) {
    var list = document.getElementById('guaxiao-actor-images-list');
    if (!list) return;
    var row = document.createElement('div');
    row.className = 'actor-image-row';
    row.style.cssText = 'display:flex;gap:8px;align-items:center;padding:6px;border:1px solid var(--border);border-radius:8px;background:var(--glass)';

    var nameInput = document.createElement('input');
    nameInput.type = 'text';
    nameInput.className = 'actor-name';
    nameInput.value = name || '';
    nameInput.placeholder = '演员名';
    nameInput.style.cssText = 'width:120px;flex-shrink:0';

    var select = document.createElement('select');
    select.className = 'actor-image-select';
    select.style.cssText = 'flex:1;min-width:0;padding:4px;border:1px solid var(--border);border-radius:4px;background:var(--glass);color:var(--text);font-size:12px';

    var searchOpt = document.createElement('option');
    searchOpt.value = '__search__';
    searchOpt.textContent = '🔍 搜索图片';
    select.appendChild(searchOpt);

    if (imagesList && imagesList.length > 0) {
        imagesList.forEach(function(imgUrl, idx) {
            var opt = document.createElement('option');
            opt.value = imgUrl;
            opt.textContent = '图片 ' + (idx + 1) + ' (' + imgUrl.substring(0, 40) + '...)';
            if (idx === 0) opt.selected = true;
            select.appendChild(opt);
        });
    } else {
        var opt = document.createElement('option');
        opt.value = image || '';
        opt.textContent = image ? '图片 (选择)' : '点击搜索获取图片';
        if (image) opt.selected = true;
        select.appendChild(opt);
    }

    var preview = document.createElement('img');
    preview.className = 'actor-image-preview';
    preview.style.cssText = 'width:40px;height:40px;object-fit:cover;border-radius:4px;border:1px solid var(--border);flex-shrink:0;background:var(--bg)';
    preview.style.display = image ? 'block' : 'none';
    preview.src = image || (imagesList && imagesList[0]) || '';
    preview.onerror = function() { this.style.display = 'none'; };

    select.onchange = function() {
        var v = select.value.trim();
        if (v === '__search__') {
            var actorName = nameInput.value.trim();
            if (!actorName) {
                alert('请先输入演员名');
                select.selectedIndex = 0;
                return;
            }
            select.disabled = true;
            select.innerHTML = '<option value="__loading__">搜索中...</option>';
            searchActorImages(actorName, select, preview, nameInput);
            return;
        }
        if (v) {
            preview.src = v;
            preview.style.display = 'block';
        } else {
            preview.style.display = 'none';
            preview.src = '';
        }
    };

    var delBtn = document.createElement('button');
    delBtn.className = 'btn btn-sm btn-danger';
    delBtn.innerHTML = '<img src="/icons/ic_close.svg" alt="" class="icon-sm">';
    delBtn.style.cssText = 'flex-shrink:0;padding:2px 8px;font-size:11px';
    delBtn.onclick = function() {
        if (list.children.length > 1) {
            row.remove();
        } else {
            nameInput.value = '';
            select.innerHTML = '<option value="__search__">🔍 搜索图片</option><option value="">点击搜索获取图片</option>';
            preview.style.display = 'none';
            preview.src = '';
        }
    };

    row.appendChild(nameInput);
    row.appendChild(select);
    row.appendChild(preview);
    row.appendChild(delBtn);
    list.appendChild(row);
}

function searchActorImages(actorName, selectEl, previewEl, nameInput) {
    guaxiaoApi('/api/guaxiao/search_actor_images?name=' + encodeURIComponent(actorName)).then(function(r) {
        selectEl.disabled = false;
        if (!r.success || !r.images || r.images.length === 0) {
            selectEl.innerHTML = '<option value="__search__">🔍 搜索图片</option><option value="">搜索无结果</option>';
            return;
        }

        var html = '<option value="__search__">🔍 搜索图片</option>';
        r.images.forEach(function(imgUrl, idx) {
            html += '<option value="' + escapeHtml(imgUrl) + '">图片 ' + (idx + 1) + ' (' + escapeHtml(imgUrl.substring(0, 40)) + '...)</option>';
        });
        selectEl.innerHTML = html;
        if (r.images.length > 0) {
            selectEl.selectedIndex = 1;
            previewEl.src = r.images[0];
            previewEl.style.display = 'block';
        }
    }).catch(function(e) {
        selectEl.disabled = false;
        selectEl.innerHTML = '<option value="__search__">🔍 搜索图片</option><option value="">搜索失败</option>';
    });
}

function collectActorImages() {
    var rows = document.querySelectorAll('#guaxiao-actor-images-list .actor-image-row');
    var result = [];
    rows.forEach(function(row) {
        var name = (row.querySelector('.actor-name') || {}).value || '';
        var select = row.querySelector('.actor-image-select');
        var image = select ? select.value : '';
        name = name.trim();
        image = image.trim();
        if (name || image) {
            result.push({name: name, image: image});
        }
    });
    return result;
}

// ===== 翻译标记 =====
function toggleTranslate(btn, field) {
    btn.classList.toggle('translate-marked');
    if (btn.classList.contains('translate-marked')) {
        btn.style.background = '#43e97b';
        btn.style.color = '#000';
        btn.innerHTML = '<img src="/icons/ic_check.svg" alt="" class="icon-sm"> 译';
    } else {
        btn.style.background = '';
        btn.style.color = '';
        btn.innerHTML = '<img src="/icons/ic_globe.svg" alt="" class="icon-sm"> 译';
    }
}

function collectTranslateFlags() {
    var flags = {};
    document.querySelectorAll('.translate-btn.translate-marked').forEach(function(btn) {
        var field = btn.getAttribute('data-field');
        if (field) {
            flags[field] = true;
        }
    });
    return flags;
}

function loadGuaxiaoPrompts() {
    fetch('/api/guaxiao/prompts')
        .then(function(r) { return r.json(); })
        .then(function(data) {
            if (!data.success) return;
            var prompts = data.prompts || [];
            document.querySelectorAll('.translate-prompt-select').forEach(function(sel) {
                var field = sel.getAttribute('data-field');
                var saved = localStorage.getItem('guaxiao_prompt_' + field) || '';
                sel.innerHTML = '<option value="">默认</option>';
                prompts.forEach(function(p) {
                    var opt = document.createElement('option');
                    opt.value = p.name;
                    opt.textContent = p.name;
                    sel.appendChild(opt);
                });
                if (saved) sel.value = saved;
            });
        })
        .catch(function() {});
}

function savePromptMemory(sel) {
    var field = sel.getAttribute('data-field');
    if (field) localStorage.setItem('guaxiao_prompt_' + field, sel.value);
}

function collectPromptNames() {
    var map = {};
    document.querySelectorAll('.translate-prompt-select').forEach(function(sel) {
        var field = sel.getAttribute('data-field');
        if (field && sel.value) map[field] = sel.value;
    });
    return map;
}

/**
 * 截帧入口。
 *
 * 原来这里用 window.prompt 让用户输入时间点。**Electron 壳里 prompt 不受支持** ——
 * 调用后不弹窗、直接返回 null，代码在 `if (frameInput === null) return;` 就退出了，
 * 表现就是「点海报框、点截帧按钮都没反应」（2026-11-20 用户报）。
 * 改为海报区内的内嵌小浮层：不依赖浏览器原生对话框，壳内和普通浏览器都能用。
 */
function generateGuaxiaoPoster() {
    if (!currentVideoId) {
        showToast('请先选择视频', 'error');
        return;
    }
    // 已有浮层就收起（再点一次当取消）
    var existing = document.getElementById('guaxiao-frame-dialog');
    if (existing) {
        existing.remove();
        return;
    }

    var box = document.getElementById('guaxiao-poster-box');
    var host = box && box.parentNode;
    if (!host) {
        // 兜底：拿不到海报容器就直接截第 1 帧，至少不静默失败
        _requestFramePoster('00:00:01');
        return;
    }

    var dlg = document.createElement('div');
    dlg.id = 'guaxiao-frame-dialog';
    dlg.style.cssText =
        'margin-top:8px;padding:9px 10px;border:1px solid rgba(120,140,255,.35);' +
        'border-radius:10px;background:rgba(20,24,40,.92);box-shadow:0 8px 20px rgba(0,0,0,.28)';
    dlg.innerHTML =
        '<input type="text" id="guaxiao-frame-input" value="00:00:01" placeholder="00:00:01" ' +
        'spellcheck="false" style="width:100%;box-sizing:border-box;padding:6px 8px;border-radius:7px;' +
        'border:1px solid rgba(255,255,255,.16);background:rgba(255,255,255,.06);color:inherit;' +
        'font:12px/1.4 ui-monospace,Consolas,monospace">' +
        '<div style="margin:6px 0 8px;font-size:11px;opacity:.62">秒数 120，或 00:02:00</div>' +
        '<div style="display:flex;gap:6px">' +
        '<button type="button" class="btn btn-sm btn-primary" id="guaxiao-frame-ok" style="flex:1">截取</button>' +
        '<button type="button" class="btn btn-sm btn-ghost" id="guaxiao-frame-cancel">取消</button>' +
        '</div>';
    box.insertAdjacentElement('afterend', dlg);

    var input = dlg.querySelector('#guaxiao-frame-input');
    input.focus();
    input.select();

    function submit() {
        var v = (input.value || '').trim() || '00:00:01';
        dlg.remove();
        _requestFramePoster(v);
    }

    dlg.querySelector('#guaxiao-frame-ok').addEventListener('click', submit);
    dlg.querySelector('#guaxiao-frame-cancel').addEventListener('click', function () {
        dlg.remove();
    });
    input.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') {
            e.preventDefault();
            submit();
        } else if (e.key === 'Escape') {
            e.preventDefault();
            dlg.remove();
        }
    });
}

/** 真正发请求截帧；frameTime 形如 120 或 00:02:00。 */
function _requestFramePoster(frameTime) {
    var posterBox = document.getElementById('guaxiao-poster-box');
    var posterText = document.getElementById('guaxiao-poster-text');
    var posterHint = document.getElementById('guaxiao-poster-hint');

    if (posterText) posterText.textContent = '生成中...';
    if (posterHint) posterHint.textContent = '正在截取 ' + frameTime + '...';
    if (posterBox) posterBox.style.cursor = 'wait';

    guaxiaoApi('/api/guaxiao/generate_poster/' + encodeURIComponent(currentVideoId), {
        method: 'POST',
        body: { frame_time: frameTime }
    }).then(function(r) {
        if (r.success && r.poster_url) {
            currentPosterUrl = r.poster_url;
            var img = document.getElementById('guaxiao-poster-img');
            if (img) {
                img.src = r.poster_url + '?t=' + Date.now();
                img.style.display = 'block';
            } else {
                var box = document.getElementById('guaxiao-poster-box');
                if (box) {
                    box.innerHTML = '<img src="' + r.poster_url + '" class="guaxiao-poster-img" id="guaxiao-poster-img">';
                }
            }
            if (posterHint) posterHint.textContent = '海报已生成（' + frameTime + '）';
            showToast('海报生成成功');
        } else {
            if (posterText) posterText.textContent = '生成失败';
            if (posterHint) posterHint.textContent = '点击重试';
            showToast(r.error || '海报生成失败', 'error');
        }
    }).catch(function(e) {
        if (posterText) posterText.textContent = '生成失败';
        if (posterHint) posterHint.textContent = '点击重试';
        showToast(e.message || '海报生成失败', 'error');
    }).finally(function() {
        if (posterBox) posterBox.style.cursor = 'pointer';
    });
}

function saveGuaxiao() {
    if (!currentVideoId) {
        showToast('请先选择视频', 'error');
        return;
    }
    var data = {
        id: currentVideoId,
        code: document.getElementById('guaxiao-code').value.trim(),
        name: document.getElementById('guaxiao-name').value.trim(),
        title: document.getElementById('guaxiao-title').value.trim(),
        poster: currentPosterUrl || '',
        year: document.getElementById('guaxiao-year').value.trim(),
        author: document.getElementById('guaxiao-author').value.trim(),
        actors: document.getElementById('guaxiao-actors').value.trim(),
        actor_images: collectActorImages(),
        tags: document.getElementById('guaxiao-tags').value.trim(),
        description: document.getElementById('guaxiao-description').value.trim(),
        duration: document.getElementById('guaxiao-duration').value.trim(),
        size: document.getElementById('guaxiao-size').value.trim(),
        fps: document.getElementById('guaxiao-fps').value.trim(),
        format: document.getElementById('guaxiao-format').value.trim(),
        resolution: document.getElementById('guaxiao-resolution').value.trim(),
        bitrate: document.getElementById('guaxiao-bitrate').value.trim(),
        index: document.getElementById('guaxiao-index').value.trim(),
        translate_flags: collectTranslateFlags(),
        prompt_names: collectPromptNames()
    };
    
    guaxiaoApi('/api/guaxiao/save', {method: 'POST', body: data}).then(function(r) {
        if (r.success) {
            if (r.translate_skipped) {
                showToast(r.translate_reason || '翻译已跳过：翻译API未启用', 'error');
            } else {
                showToast('保存成功');
            }
            if (r.index) {
                document.getElementById('guaxiao-index').value = r.index;
            }
            document.querySelectorAll('.translate-btn.translate-marked').forEach(function(btn) {
                btn.classList.remove('translate-marked');
                btn.style.background = '';
                btn.style.color = '';
                btn.innerHTML = '<img src="/icons/ic_globe.svg" alt="" class="icon-sm"> 译';
            });
        } else {
            showToast(r.error || '保存失败', 'error');
        }
    }).catch(function(e) { showToast(e.message, 'error'); });
}

function shortenVideoFilename(vidId, curName) {
    if (!vidId) return;
    var base = curName ? curName.replace(/\.[^.]+$/, '') : '';
    var estShort = base ? base.length : 0;
    var hint = '';
    if (estShort > 0) {
        var h = 0;
        for (var i = 0; i < base.length; i++) {
            var c = base.charCodeAt(i);
            h = ((h << 5) - h) + c;
            h |= 0;
        }
        var hHex = (h >>> 0).toString(16).padStart(8, '0').slice(0, 6);
        var prefix = base.slice(0, 8).replace(/[\s._\-]+$/, '');
        if (prefix.length < 1) prefix = base.slice(0, 8);
        var ext = curName ? curName.slice(curName.lastIndexOf('.')) : '';
        var estName = prefix + '_' + hHex + ext;
        hint = '\n预计新文件名: ' + estName;
    }
    if (!confirm('确定要缩短该视频的物理文件名吗？\n\n原文件名: ' + (curName || vidId) + '\n\n此操作会重命名视频文件，并同步更新元数据目录、字幕目录和刮削索引。' + hint + '\n\n建议关闭其他正在访问该视频的程序。')) {
        return;
    }
    showToast('正在缩短文件名...', 'info');
    guaxiaoApi('/api/guaxiao/shorten_name', {
        method: 'POST',
        body: { vid_id: vidId, confirm: true }
    }).then(function(r) {
        if (r.success) {
            showToast('缩短成功: ' + r.original_name + ' → ' + r.short_name);
            // 刷新当前模式的列表
            var mode = currentGuaxiaoMode || 'scraped';
            loadGuaxiaoList(mode);
            // 如果正在编辑的就是这个视频，刷新工作区
            if (currentVideoId === vidId || currentVideoId === r.old_vid_id) {
                currentVideoId = r.new_vid_id;
                loadGuaxiaoVideo(r.new_vid_id);
            }
        } else {
            showToast(r.error || '缩短失败', 'error');
        }
    }).catch(function(e) { showToast(e.message || '缩短失败', 'error'); });
}


function copyOriginalVideoName(vidId) {
    if (!vidId) return;
    guaxiaoApi('/api/guaxiao/copy_original_name', {
        method: 'POST',
        body: { vid_id: vidId }
    }).then(function(r) {
        if (!r.success) {
            showToast(r.error || '查询失败', 'error');
            return;
        }
        var nameToCopy = r.original_name || r.current_name || '';
        var tag = r.is_shortened ? '（映射回原名）' : '（当前名即为原名）';
        try {
            if (navigator.clipboard && navigator.clipboard.writeText) {
                navigator.clipboard.writeText(nameToCopy).then(function() {
                    showToast('已复制: ' + nameToCopy.slice(0, 28) + (nameToCopy.length > 28 ? '...' : '') + tag);
                }).catch(function() {
                    fallbackCopy(nameToCopy, tag);
                });
            } else {
                fallbackCopy(nameToCopy, tag);
            }
        } catch (_) {
            fallbackCopy(nameToCopy, tag);
        }
    }).catch(function(e) { showToast(e.message || '查询失败', 'error'); });

    function fallbackCopy(text, tag) {
        try {
            var ta = document.createElement('textarea');
            ta.value = text;
            ta.style.position = 'fixed';
            ta.style.left = '-9999px';
            document.body.appendChild(ta);
            ta.select();
            document.execCommand('copy');
            document.body.removeChild(ta);
            showToast('已复制: ' + text.slice(0, 28) + (text.length > 28 ? '...' : '') + (tag || ''));
        } catch (_) {
            // 原来这里用 prompt 兜底，Electron 壳里 prompt 不存在 → 点了没反应。
            // 改为内嵌可选面板：文本直接 prefill + 自动 select，用户按 Ctrl+C 即可。
            _showCopyPanel(text);
        }
    }

    function _showCopyPanel(text) {
        var old = document.getElementById('guaxiao-copy-panel');
        if (old) old.remove();

        var p = document.createElement('div');
        p.id = 'guaxiao-copy-panel';
        p.style.cssText =
            'position:fixed;left:50%;top:18%;transform:translateX(-50%);z-index:2147483002;' +
            'width:min(560px,86vw);padding:14px 16px;border-radius:12px;background:rgba(20,24,40,.97);' +
            'border:1px solid rgba(120,140,255,.32);box-shadow:0 16px 44px rgba(0,0,0,.5)';
        p.innerHTML =
            '<div style="font-size:12px;opacity:.75;margin-bottom:8px">自动复制失败，请手动选中下面文本复制（Ctrl+C）</div>' +
            '<textarea readonly id="guaxiao-copy-text" spellcheck="false" style="width:100%;height:120px;' +
            'box-sizing:border-box;background:rgba(255,255,255,.06);color:inherit;border:1px solid ' +
            'rgba(255,255,255,.16);border-radius:8px;padding:8px;resize:vertical;' +
            'font:12px/1.5 ui-monospace,Consolas,monospace"></textarea>' +
            '<div style="margin-top:10px;text-align:right">' +
            '<button type="button" class="btn btn-sm btn-primary" id="guaxiao-copy-close">关闭</button></div>';
        document.body.appendChild(p);

        var ta = p.querySelector('#guaxiao-copy-text');
        ta.value = text;
        ta.focus();
        ta.select();
        p.querySelector('#guaxiao-copy-close').addEventListener('click', function () { p.remove(); });
    }
}

function deleteGuaxiaoVideo(vidId) {
    if (!vidId) return;
    guaxiaoApi('/api/guaxiao/delete/' + encodeURIComponent(vidId), {method: 'POST'}).then(function(r) {
        if (r.success) {
            showToast('已删除');
            if (currentVideoId === vidId) {
                document.getElementById('guaxiao-workspace').innerHTML = `
                    <div class="empty-state">
                        <div class="empty-icon"><img src="/icons/ic_video.svg" alt="" class="icon-lg"></div>
                        <div class="empty-text">请选择视频进行刮削</div>
                        <div class="empty-hint">点击上方按钮查看未刮削或已刮削的视频列表</div>
                    </div>`;
                currentVideoId = '';
                currentPosterUrl = '';
            }
            loadGuaxiaoList('scraped');
        } else {
            showToast(r.error || '删除失败', 'error');
        }
    }).catch(function(e) { showToast(e.message, 'error'); });
}

function rescrapeAllVideos() {
    if (!confirm('确定要重新刮削所有已刮削视频吗？\n这将会把列表中所有视频重新加载到未刮削状态。')) {
        return;
    }
    guaxiaoApi('/api/guaxiao/rescrape_all', {method: 'POST'}).then(function(r) {
        if (r.success) {
            showToast(r.message || '已重置所有刮削数据');
            closeGuaxiaoListModal();
        } else {
            showToast(r.error || '重置失败', 'error');
        }
    }).catch(function(e) { showToast(e.message, 'error'); });
}

// ===== 待手工处理 - 回退至未刮削状态 =====
function renderManualRestoreList(list) {
    var container = document.getElementById('guaxiao-manual-list');
    if (!container) return;
    if (!list || !list.length) {
        container.innerHTML = '<div style="padding:20px;text-align:center;color:var(--text3);font-size:12px">暂无待手工处理视频</div>';
        _manualRestoreSelectedIds.clear();
        updateManualSelectedCount();
        return;
    }
    var html = '';
    list.forEach(function(v, idx) {
        var id = v.id || '';
        var isSelected = _manualRestoreSelectedIds.has(id);
        html += '<label style="display:flex;align-items:center;gap:8px;padding:6px 8px;border-bottom:1px solid var(--border);cursor:pointer;font-size:12px;word-break:break-all' + (isSelected ? ';background:var(--glass-hover)' : '') + '">' +
                '<input type="checkbox" class="guaxiao-manual-item-cb" data-vid-id="' + escapeHtml(id) + '"' + (isSelected ? ' checked' : '') + ' onchange="onManualItemCheck(this)">' +
                '<span style="flex:1;color:var(--text)">' + escapeHtml(v.title || v.name || id) + '</span>' +
                '<span style="color:var(--text3);font-size:11px">#' + v.index + '</span>' +
                '</label>';
    });
    container.innerHTML = html;
    // 同步全选状态
    var selAllCb = document.getElementById('guaxiao-manual-select-all');
    if (selAllCb) {
        selAllCb.checked = _manualRestoreSelectedIds.size > 0 && _manualRestoreSelectedIds.size === list.length;
    }
    updateManualSelectedCount();
}

function onManualItemCheck(cb) {
    var vidId = cb.getAttribute('data-vid-id');
    if (!vidId) return;
    if (cb.checked) {
        _manualRestoreSelectedIds.add(vidId);
    } else {
        _manualRestoreSelectedIds.delete(vidId);
    }
    updateManualSelectedCount();
    // 同步全选
    var allCbs = document.querySelectorAll('.guaxiao-manual-item-cb');
    var selAll = document.getElementById('guaxiao-manual-select-all');
    if (selAll) {
        selAll.checked = allCbs.length > 0 && _manualRestoreSelectedIds.size === allCbs.length;
    }
}

function toggleSelectAllManual(checkbox) {
    var checked = checkbox.checked;
    _manualRestoreSelectedIds.clear();
    document.querySelectorAll('.guaxiao-manual-item-cb').forEach(function(cb) {
        cb.checked = checked;
        var vidId = cb.getAttribute('data-vid-id');
        if (checked && vidId) {
            _manualRestoreSelectedIds.add(vidId);
        }
    });
    updateManualSelectedCount();
    renderManualRestoreList(_manualRestoreCache);
}

function updateManualSelectedCount() {
    var el = document.getElementById('guaxiao-manual-selected-count');
    if (el) el.textContent = '已选 ' + _manualRestoreSelectedIds.size + ' 个';
    var btn = document.getElementById('guaxiao-manual-restore-btn');
    if (btn) {
        btn.disabled = _manualRestoreSelectedIds.size === 0;
        btn.style.opacity = btn.disabled ? '0.4' : '1';
        btn.style.cursor = btn.disabled ? 'not-allowed' : 'pointer';
    }
}

function restoreManualToUnscraped() {
    if (_manualRestoreSelectedIds.size === 0) {
        showToast('请先选择要回退的视频', 'warning');
        return;
    }
    var ids = Array.from(_manualRestoreSelectedIds);
    var deleteMetaEl = document.getElementById('guaxiao-manual-delete-meta');
    var deleteMeta = deleteMetaEl ? deleteMetaEl.checked : true;
    var msg = '确定要将选中的 ' + ids.length + ' 个待手工处理视频回退为未刮削状态？\n' +
        (deleteMeta ? '将同时删除对应的元数据目录（海报等）。' : '元数据目录将保留。');
    if (!confirm(msg)) return;

    var btn = document.getElementById('guaxiao-manual-restore-btn');
    var origText = btn ? btn.innerHTML : '';
    if (btn) { btn.disabled = true; btn.innerHTML = '回退中...'; }

    guaxiaoApi('/api/guaxiao/restore_unscraped', {
        method: 'POST',
        body: { vid_ids: ids, delete_metadata: deleteMeta }
    }).then(function(r) {
        if (btn) { btn.disabled = false; btn.innerHTML = origText; }
        if (!r || !r.success) {
            showToast(r && r.error ? r.error : '回退失败', 'error');
            updateManualSelectedCount();
            return;
        }
        // 清空已选（被跳过的可能仍存在）
        var restoredSet = new Set(r.restored || []);
        ids.forEach(function(vidId) {
            if (restoredSet.has(vidId)) {
                _manualRestoreSelectedIds.delete(vidId);
            }
        });
        if (r.skipped && r.skipped.length) {
            var reasons = r.skipped.map(function(s) { return s.reason || '已跳过'; }).join('；');
            showToast('已回退 ' + r.restored_count + ' 个；跳过 ' + r.skipped_count + ' 个（' + reasons + '）', 'warning');
        } else {
            showToast(r.message || ('已回退 ' + r.restored_count + ' 个视频'), 'success');
        }
        // 重新加载列表
        loadGuaxiaoList('manual');
    }).catch(function(e) {
        if (btn) { btn.disabled = false; btn.innerHTML = origText; }
        showToast(e.message || '请求异常', 'error');
        updateManualSelectedCount();
    });
}
