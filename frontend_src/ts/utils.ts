/**
 * 全局工具函数（统一实现，消除跨文件重复定义）
 * 提供 showToast / getCSRFToken / ensureCSRF
 * 所有 HTML 应在其他 JS 之前引用本文件
 *
 * ⚠️ 本文件是 `frontend/web/js/utils.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/utils.js`，文件名/路径不变。
 *    改 .ts → 跑 frontend_src\build_ts.bat → 手动重启服务。
 *    逻辑与原 .js 100% 等价，仅做最小类型标注。
 */
window.PcloudUtils = (function() {
    var CSRF = '';

    function getCSRFToken(): string {
        if (CSRF) return CSRF;
        var meta = document.querySelector('meta[name="csrf-token"]') as HTMLMetaElement | null;
        return meta ? meta.content : '';
    }

    function ensureCSRF(): Promise<string> {
        if (CSRF) return Promise.resolve(CSRF);
        return fetch('/api/auth/csrf_token').then(function(r) { return r.json(); }).then(function(d) {
            CSRF = d.csrf_token || '';
            return CSRF;
        });
    }

    // ===== 资源物理文件缺失检查（视频/书籍点击时，防误删的元数据清理）=====
    // opts: {kind:'video'|'book', api, path, label, proceed, refresh}
    //   api    接口前缀覆盖（默认取 kind；书籍域前缀为 books）
    //   path    原始相对路径（未编码）；label 提示用名称；proceed 正常进入；
    //   refresh 清理成功后的列表刷新回调。
    function handleMissingSource(opts: {
        kind?: string;
        api?: string;
        path?: string;
        label?: string;
        proceed?: () => void;
        refresh?: () => void;
    }): void {
        var api = opts.api || opts.kind;
        var path = opts.path || '';
        var proceed = opts.proceed || function() {};
        var refresh = opts.refresh || function() {};
        if (!path) { proceed(); return; }
        fetch('/api/' + api + '/source_check?path=' + encodeURIComponent(path))
            .then(function(r) { return r.json(); })
            .then(function(d) {
                // 检查失败 / 存储根离线 / 文件仍在：一律按正常流程继续，绝不误删
                if (!d || d.success === false || d.root_ok !== true || d.exists !== false) {
                    proceed();
                    return;
                }
                var name = opts.label || path.split(/[\/\\]/).pop();
                var msg = '「' + name + '」的物理文件已不存在。\n是否删除它的元数据？（磁盘文件不会被删除）';
                if (typeof window.showConfirm === 'function') {
                    window.showConfirm(msg, function() { _purgeMissing(api, path, refresh); }, '文件已缺失');
                } else if (window.confirm(msg)) {
                    _purgeMissing(api, path, refresh);
                }
            })
            .catch(function() { proceed(); });
    }

    function _purgeMissing(api: string, path: string, refresh: () => void): void {
        ensureCSRF().then(function() {
            return fetch('/api/' + api + '/purge_missing', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': getCSRFToken() },
                body: JSON.stringify({ path: path })
            });
        }).then(function(r) { return r.json(); }).then(function(res) {
            if (res && res.success) {
                showToast(res.message || '已清理元数据');
                refresh();
            } else {
                showToast((res && res.error) || '清理失败', 'error');
            }
        }).catch(function() { showToast('清理失败，请稍后重试', 'error'); });
    }

    function showToast(msg: string, type?: string): void {
        // 1) 优先调用 auroraToast（全站通用）
        if (typeof auroraToast === 'function') {
            auroraToast(msg, type);
            return;
        }
        // 2) 其次使用页面中已存在的 #toast 元素（如播放器页面）
        var existing = document.getElementById('toast') as (HTMLElement & { _toastTimer?: number }) | null;
        if (existing) {
            existing.textContent = msg;
            existing.classList.add('show');
            clearTimeout(existing._toastTimer);
            existing._toastTimer = setTimeout(function() { existing.classList.remove('show'); }, 2000) as unknown as number;
            return;
        }
        // 3) 兜底：创建临时 div
        var el = document.createElement('div');
        el.style.cssText = 'position:fixed;top:20px;right:20px;padding:12px 20px;border-radius:8px;font-size:13px;z-index:10000;animation:slideIn 0.3s ease;color:#fff;';
        if (type === 'error') {
            el.style.background = '#e5535b';
        } else {
            el.style.background = '#43e97b';
        }
        el.textContent = msg;
        document.body.appendChild(el);
        setTimeout(function() { el.remove(); }, 3000);
    }

    return {
        getCSRFToken: getCSRFToken,
        ensureCSRF: ensureCSRF,
        showToast: showToast,
        handleMissingSource: handleMissingSource
    };
})();

// 暴露到全局，保持向后兼容（HTML onclick 直接调用）
window.showToast = window.PcloudUtils.showToast;
window.getCSRFToken = window.PcloudUtils.getCSRFToken;
window.ensureCSRF = window.PcloudUtils.ensureCSRF;

// ===== 字幕格式转 WebVTT（客户端，用于本地字幕文件 ass/ssa/sub/smi） =====
// 浏览器原生 <track> 仅支持 WebVTT，本地文件不经过后端转换，故在此前端转换。
function _subMsToVtt(ms: number): string {
    ms = Math.max(0, Math.floor(Number(ms) || 0));
    var h = Math.floor(ms / 3600000);
    var m = Math.floor((ms % 3600000) / 60000);
    var s = Math.floor((ms % 60000) / 1000);
    var r = ms % 1000;
    function pad(n: any, l: number): string { n = String(n); return n.length >= l ? n : ('000' + n).slice(-l); }
    return pad(h, 2) + ':' + pad(m, 2) + ':' + pad(s, 2) + '.' + pad(r, 3);
}
function _subAssTimeToVtt(t: string): string | null {
    var m = /^(\d+):(\d{2}):(\d{2})\.(\d{2})$/.exec(String(t).trim());
    if (!m) return null;
    function pad(n: any, l: number): string { n = String(n); return n.length >= l ? n : ('000' + n).slice(-l); }
    return pad(m[1], 2) + ':' + m[2] + ':' + m[3] + '.' + m[4] + '0';
}
function _subFrameToVtt(frame: number): string {
    var seconds = frame / 25.0;
    return _subMsToVtt(seconds * 1000);
}
function _subAssToVtt(content: string): string {
    var out = ['WEBVTT', ''];
    var inEvents = false;
    content.split(/\r?\n/).forEach(function (line) {
        var l = line.trim();
        if (!l) return;
        if (l.charAt(0) === '[') { inEvents = l.toLowerCase() === '[events]'; return; }
        if (!inEvents || l.toLowerCase().indexOf('dialogue:') !== 0) return;
        var parts = l.split(',');
        if (parts.length < 10) return;
        var start = _subAssTimeToVtt(parts[1]);
        var end = _subAssTimeToVtt(parts[2]);
        if (!start || !end) return;
        var text = parts.slice(9).join(',').replace(/\{[^}]*\}/g, '').replace(/\\[Nn]/g, ' ').trim();
        if (!text) return;
        out.push(start + ' --> ' + end);
        out.push(text);
        out.push('');
    });
    return out.join('\n');
}
function _subSrtToVtt(content: string): string {
    var out = ['WEBVTT', ''];
    var lines = content.split(/\r?\n/);
    for (var i = 0; i < lines.length; i++) {
        var line = lines[i].trim();
        if (/^\d+$/.test(line) && i + 1 < lines.length && lines[i + 1].indexOf('-->') >= 0) { i++; continue; }
        if (line.indexOf('-->') >= 0) {
            out.push(line.replace(/(\d{2}:\d{2}:\d{2}),(\d{3})/g, '$1.$2'));
        } else {
            out.push(line);
        }
    }
    return out.join('\n');
}
function _subSubToVtt(content: string): string {
    if (content.indexOf('-->') >= 0) return _subSrtToVtt(content);
    var out = ['WEBVTT', ''];
    content.split(/\r?\n/).forEach(function (line) {
        var m = /\{(\d+)\}\{(\d+)\}(.*)/.exec(line.trim());
        if (!m) return;
        var text = (m[3] || '').trim();
        if (!text) return;
        out.push(_subFrameToVtt(parseInt(m[1], 10)) + ' --> ' + _subFrameToVtt(parseInt(m[2], 10)));
        out.push(text);
        out.push('');
    });
    return out.join('\n');
}
function _subSmiToVtt(content: string): string {
    var out = ['WEBVTT', ''];
    var re = /<SYNC\s+Start=(\d+)\s*>(.*?)(?=<SYNC|<\/BODY>|$)/gi;
    var m: RegExpExecArray | null, pendStart: number | null = null, pendText: string[] = [];
    while ((m = re.exec(content)) !== null) {
        var startMs = parseInt(m[1], 10);
        var text = m[2].replace(/<[^>]+>/g, '').replace(/&nbsp;/g, ' ').trim();
        if (!text) continue;
        if (pendStart !== null) {
            out.push(_subMsToVtt(pendStart) + ' --> ' + _subMsToVtt(startMs));
            out.push(pendText.join(''));
            out.push('');
        }
        pendStart = startMs;
        pendText = [text];
    }
    if (pendStart !== null) {
        out.push(_subMsToVtt(pendStart) + ' --> ' + _subMsToVtt(pendStart + 2000));
        out.push(pendText.join(''));
        out.push('');
    }
    return out.join('\n');
}
window.convertSubtitleToVtt = function (content: string, ext: string): string {
    ext = String(ext || '').toLowerCase();
    content = String(content || '');
    if (ext === 'srt') return _subSrtToVtt(content);
    if (ext === 'ass' || ext === 'ssa') return _subAssToVtt(content);
    if (ext === 'sub') return _subSubToVtt(content);
    if (ext === 'smi') return _subSmiToVtt(content);
    return content;
};
