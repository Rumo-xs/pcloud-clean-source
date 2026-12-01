/**
 * 设置页 · 本地能力（能力包）面板。
 *
 * 数据源：GET /api/aihub/packs  → {packs:[...], job:{state,id,lines}, restart_required}
 * 写操作：POST /api/aihub/packs/{install,uninstall,toggle}（仅管理员，走 window._aihPost）
 *
 * 设计取舍：安装是长任务（torch 几 GB），所以只轮询状态、不在前端算进度百分比；
 * pip 输出原样展示，避免"看着像卡住"。
 */
(function () {
  'use strict';

  var root = document.getElementById('aihp-list');
  if (!root) return;
  var logBox = document.getElementById('aihp-log');
  var logPre = document.getElementById('aihp-log-pre');
  var timer = null;
  var isAdmin = false;

  function fmtSize(n) {
    if (!n) return '';
    if (n > 1024 * 1024 * 1024) return (n / 1073741824).toFixed(1) + ' GB';
    return Math.round(n / 1048576) + ' MB';
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function badge(text, cls) {
    return '<span style="display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;' +
      'border:1px solid var(--border);color:' + (cls === 'on' ? 'var(--ok,#2ea043)' : 'var(--text3)') + '">' +
      esc(text) + '</span>';
  }

  function render(data) {
    isAdmin = !!data.is_admin;
    var job = data.job || {};
    var html = '';
    if (data.restart_required) {
      html += '<div style="margin:0 0 10px;padding:8px 12px;border-radius:8px;font-size:12px;' +
        'background:rgba(240,160,40,.10);border:1px solid rgba(240,160,40,.35);color:var(--text2)">' +
        '能力包已变更，<b>重启 Smedia 后生效</b>。</div>';
    }
    var busy = job.state === 'running';
    (data.packs || []).forEach(function (p) {
      var st = p.installed ? (p.enabled ? badge('已启用', 'on') : badge('已禁用')) : badge('未安装');
      var btn = '';
      if (busy) {
        btn = '<button class="btn btn-secondary btn-sm" disabled>任务进行中…</button>';
      } else if (!p.installed) {
        btn = isAdmin
          ? '<button class="btn btn-primary btn-sm" data-act="install" data-id="' + esc(p.id) + '">安装</button>'
          : '<span style="font-size:12px;color:var(--text3)">需管理员安装</span>';
      } else {
        btn = (isAdmin
          ? '<button class="btn btn-secondary btn-sm" data-act="toggle" data-id="' + esc(p.id) +
            '" data-enabled="' + (p.enabled ? '0' : '1') + '">' + (p.enabled ? '禁用' : '启用') + '</button>' +
            '<button class="btn btn-secondary btn-sm" data-act="uninstall" data-id="' + esc(p.id) +
            '" style="margin-left:6px">卸载</button>'
          : '<span style="font-size:12px;color:var(--text3)">需管理员操作</span>');
      }
      html += '<div style="display:flex;gap:14px;align-items:flex-start;padding:12px;margin-bottom:10px;' +
        'border:1px solid var(--border);border-radius:10px;background:var(--bg2)">' +
        '<div style="flex:1;min-width:0">' +
        '<div style="display:flex;gap:8px;align-items:center;margin-bottom:4px">' +
        '<b style="font-size:13px">' + esc(p.name) + '</b>' + st +
        '<span style="font-size:11px;color:var(--text3)">' + esc(p.size) +
        (p.installed && p.actual_bytes ? ' · 实占 ' + fmtSize(p.actual_bytes) : '') + '</span></div>' +
        '<div style="font-size:12px;color:var(--text2);line-height:1.7">' + esc(p.desc) + '</div>' +
        (p.warning ? '<div style="font-size:11px;color:var(--warn,#d29922);margin-top:4px">注意：' +
          esc(p.warning) + '</div>' : '') +
        (p.installed_at ? '<div style="font-size:11px;color:var(--text3);margin-top:4px">安装于 ' +
          esc(p.installed_at) + '</div>' : '') +
        '</div><div style="display:flex;gap:6px;flex-shrink:0">' + btn + '</div></div>';
    });
    html += '<div style="font-size:11px;color:var(--text3);padding:2px 0">安装目录：' +
      esc(data.packs_root || '') + '</div>';
    root.innerHTML = html;

    if (busy && job.lines && job.lines.length) {
      logBox.style.display = '';
      logPre.textContent = job.lines.join('\n');
      logPre.scrollTop = logPre.scrollHeight;
    } else if (job.state === 'done' || job.state === 'failed') {
      logBox.style.display = '';
      logPre.textContent = (job.lines || []).join('\n');
    }
    if (busy) schedule(1500); else schedule(6000);
  }

  function schedule(ms) {
    if (timer) clearTimeout(timer);
    timer = setTimeout(load, ms);
  }

  function load() {
    fetch('/api/aihub/packs', { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d || !d.success) throw new Error((d && d.error) || '加载失败');
        render(d);
      })
      .catch(function (e) {
        root.innerHTML = '<div style="color:var(--danger,#e5534b);font-size:12px">' +
          esc(e.message) + '</div>';
        schedule(8000);
      });
  }

  root.addEventListener('click', function (ev) {
    var btn = ev.target.closest('button[data-act]');
    if (!btn) return;
    var act = btn.getAttribute('data-act');
    var id = btn.getAttribute('data-id');
    if (act === 'uninstall' && !confirm('卸载「' + id + '」会删除已安装的依赖文件，继续？')) return;
    if (act === 'install' && !confirm('安装「' + id + '」会下载数 GB 依赖，继续？')) return;
    btn.disabled = true;
    var body = { id: id };
    if (act === 'toggle') body.enabled = btn.getAttribute('data-enabled') === '1';
    window._aihPost('/api/aihub/packs/' + act, body)
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d.success) throw new Error(d.error || '操作失败');
        if (typeof window._aihToast === 'function') window._aihToast('已提交', 'success');
        load();
      })
      .catch(function (e) {
        btn.disabled = false;
        if (typeof window._aihToast === 'function') window._aihToast(e.message, 'error');
      });
  });

  load();
})();
