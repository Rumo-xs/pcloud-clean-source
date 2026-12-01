/**
 * ui_prompt.js — 通用输入浮层，替代 window.prompt。
 *
 * 为什么需要：**Electron 壳不支持 window.prompt** —— 调用后不弹窗、直接返回 null。
 * 凡是"点了没反应"的输入类交互，根因基本都是它（2026-11-20 截帧问题就是这么查出来的）。
 *
 * 用法（异步）：
 *   const v = await uiPrompt({ title: '重命名', defaultValue: oldName });
 *   if (v == null) return;              // 取消
 *   const name = v.trim();              // 确定（可能是空串）
 *
 * 只读复制用 uiCopyPanel(title, text)。
 */
(function () {
  'use strict';

  var OVERLAY_ID = 'ui-prompt-overlay';

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  /**
   * @param {Object} opts
   *   title       标题
   *   desc        说明文字
   *   defaultValue 默认值
   *   placeholder 占位符
   *   multiline   true = 多行（Ctrl/Cmd+Enter 提交）
   *   okText / cancelText
   *   validate    返回错误文案则拦截；返回空表示通过
   * @returns {Promise<string|null>} 取消返回 null
   */
  window.uiPrompt = function (opts) {
    opts = opts || {};
    var title = opts.title || '';
    var desc = opts.desc || '';
    var def = opts.defaultValue == null ? '' : String(opts.defaultValue);
    var ph = opts.placeholder || '';
    var multiline = !!opts.multiline;
    var okText = opts.okText || '确定';
    var cancelText = opts.cancelText || '取消';
    var validate = typeof opts.validate === 'function' ? opts.validate : null;

    return new Promise(function (resolve) {
      var old = document.getElementById(OVERLAY_ID);
      if (old) old.remove();

      var wrap = document.createElement('div');
      wrap.id = OVERLAY_ID;
      wrap.style.cssText =
        'position:fixed;top:0;left:0;right:0;bottom:0;z-index:2147483003;' +
        'display:flex;align-items:center;justify-content:center;background:rgba(0,0,0,.42)';

      var inputStyle =
        'width:100%;box-sizing:border-box;padding:9px 11px;border-radius:9px;' +
        'border:1px solid rgba(255,255,255,.18);background:rgba(255,255,255,.07);' +
        'color:inherit;font-size:13px;line-height:1.6;outline:none';

      var field = multiline
        ? '<textarea id="ui-prompt-input" rows="4" spellcheck="false" placeholder="' + esc(ph) +
          '" style="' + inputStyle + ';resize:vertical"></textarea>'
        : '<input id="ui-prompt-input" type="text" spellcheck="false" placeholder="' + esc(ph) +
          '" style="' + inputStyle + '">';

      wrap.innerHTML =
        '<div style="width:min(420px,88vw);padding:16px 18px;border-radius:14px;' +
        'background:rgba(22,26,42,.98);border:1px solid rgba(120,140,255,.28);' +
        'box-shadow:0 18px 50px rgba(0,0,0,.55)">' +
        (title ? '<div style="font-size:13.5px;font-weight:600;margin-bottom:6px">' + esc(title) + '</div>' : '') +
        (desc ? '<div style="font-size:11.5px;opacity:.62;margin-bottom:8px">' + esc(desc) + '</div>' : '') +
        field +
        '<div style="margin-top:12px;display:flex;gap:8px;justify-content:flex-end">' +
        '<button type="button" class="btn btn-sm btn-ghost" id="ui-prompt-cancel">' + esc(cancelText) + '</button>' +
        '<button type="button" class="btn btn-sm btn-primary" id="ui-prompt-ok">' + esc(okText) + '</button>' +
        '</div></div>';

      document.body.appendChild(wrap);

      var input = wrap.querySelector('#ui-prompt-input');
      input.value = def;
      // 容器是普通 div，主题变量在 body 上，直接继承即可
      input.focus();
      if (!multiline) {
        try { input.select(); } catch (e) { /* 某些环境不支持 */ }
      }

      function submit() {
        var v = input.value;
        if (validate) {
          var msg = validate(v);
          if (msg) {
            input.style.borderColor = 'rgba(243,139,168,.8)';
            input.title = msg;
            if (typeof window.showToast === 'function') window.showToast(msg, 'error');
            input.focus();
            return;
          }
        }
        close(v);
      }

      function close(val) {
        document.removeEventListener('keydown', onKey, true);
        wrap.remove();
        resolve(val);
      }

      function onKey(e) {
        if (e.key === 'Escape') {
          e.preventDefault();
          e.stopPropagation();
          close(null);
        } else if (e.key === 'Enter' && (multiline ? (e.ctrlKey || e.metaKey) : true)) {
          e.preventDefault();
          e.stopPropagation();
          submit();
        }
      }

      wrap.querySelector('#ui-prompt-ok').addEventListener('click', submit);
      wrap.querySelector('#ui-prompt-cancel').addEventListener('click', function () { close(null); });
      wrap.addEventListener('mousedown', function (e) {
        if (e.target === wrap) close(null);
      });

      document.addEventListener('keydown', onKey, true);
    });
  };

  /**
   * 只读复制面板：替代 `prompt('请复制…', text)` 这种"拿 prompt 当展示框"的用法。
   */
  window.uiCopyPanel = function (title, text) {
    var old = document.getElementById('ui-copy-overlay');
    if (old) old.remove();

    var wrap = document.createElement('div');
    wrap.id = 'ui-copy-overlay';
    wrap.style.cssText =
      'position:fixed;top:0;left:0;right:0;bottom:0;z-index:2147483003;' +
      'display:flex;align-items:center;justify-content:center;background:rgba(0,0,0,.42)';
    wrap.innerHTML =
      '<div style="width:min(560px,88vw);padding:16px 18px;border-radius:14px;' +
      'background:rgba(22,26,42,.98);border:1px solid rgba(120,140,255,.28);' +
      'box-shadow:0 18px 50px rgba(0,0,0,.55)">' +
      '<div style="font-size:13.5px;font-weight:600;margin-bottom:8px">' + esc(title || '复制') + '</div>' +
      '<textarea readonly id="ui-copy-text" rows="4" spellcheck="false" style="' +
      'width:100%;box-sizing:border-box;padding:9px 11px;border-radius:9px;' +
      'border:1px solid rgba(255,255,255,.18);background:rgba(255,255,255,.07);' +
      'color:inherit;font:12px/1.6 ui-monospace,Consolas,monospace;resize:vertical"></textarea>' +
      '<div style="margin-top:12px;display:flex;gap:8px;justify-content:flex-end">' +
      '<button type="button" class="btn btn-sm btn-primary" id="ui-copy-close">关闭</button></div></div>';

    document.body.appendChild(wrap);
    var ta = wrap.querySelector('#ui-copy-text');
    ta.value = text == null ? '' : String(text);
    ta.focus();
    ta.select();

    function close() {
      wrap.remove();
      document.removeEventListener('keydown', onKey, true);
    }
    function onKey(e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        close();
      }
    }
    wrap.querySelector('#ui-copy-close').addEventListener('click', close);
    wrap.addEventListener('mousedown', function (e) {
      if (e.target === wrap) close();
    });
    document.addEventListener('keydown', onKey, true);
  };

  /** 复制到剪贴板：现代 API 优先，失败再退回只读面板。 */
  window.uiCopy = function (text, okMsg) {
    text = text == null ? '' : String(text);
    var done = function () {
      if (typeof window.showToast === 'function') {
        window.showToast(okMsg || ('已复制: ' + (text.length > 28 ? text.slice(0, 28) + '…' : text)));
      }
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, function () { window.uiCopyPanel('请手动复制', text); });
      return;
    }
    try {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.left = '-9999px';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
      done();
    } catch (e) {
      window.uiCopyPanel('请手动复制', text);
    }
  };
})();
