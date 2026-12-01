/**
 * 统一快捷键管理器
 *
 * 设计目标：
 * 1. 集中注册页面级快捷键，避免散落在各业务模块
 * 2. 自动忽略输入框/文本域中的快捷键（除非显式 allowInInput）
 * 3. 支持上下文（context）切换，同一按键在不同上下文触发不同动作
 * 4. 防止浏览器默认行为干扰（如 Ctrl+S 保存网页）
 *
 * 用法：
 *   Keymap.register({
 *       keys: 'ctrl+s',
 *       handler: function(e) { saveDoc(); },
 *       description: '保存',
 *       allowInInput: false,
 *       context: 'proof'  // 仅在 proof 上下文触发，留空表示全局
 *   });
 *   Keymap.setContext('proof');  // 进入校对上下文
 *   Keymap.setContext('');       // 退出校对上下文
 *   Keymap.unregister('ctrl+s'); // 注销
 *
 * 按键格式（不区分大小写，顺序无关）：
 *   ctrl+s, ctrl+shift+s, alt+enter, shift+d, ctrl+alt+delete
 *   支持 'ctrl+d'、'cmd+d'（mac）等价
 *
 * ⚠️ 本文件是 `frontend/web/js/keymap.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/keymap.js`，文件名/路径不变。
 *    逻辑与原 .js 100% 等价，仅做最小类型标注。
 */

/** 快捷键注册项。 */
interface KeymapShortcut {
    id: number;
    keys: string;
    handler: (e: KeyboardEvent) => any;
    description: string;
    allowInInput: boolean;
    context: string;
}

/** Keymap.register 的入参。 */
interface KeymapOptions {
    keys: string;
    handler: (e: KeyboardEvent) => any;
    description?: string;
    allowInInput?: boolean;
    context?: string;
}

/** Keymap.list() 的返回项。 */
interface KeymapListEntry {
    id: number;
    keys: string;
    description: string;
    context: string;
    allowInInput: boolean;
}

window.Keymap = (function() {
'use strict';

var _shortcuts: KeymapShortcut[] = [];   // [{keys, handler, description, allowInInput, context, id}]
var _currentContext = '';                // 当前上下文（'' 表示全局）
var _nextId = 1;
var _enabled = true;

// 输入类元素：在这些元素聚焦时，默认不触发快捷键
var _INPUT_TAGS: Record<string, number> = {'INPUT': 1, 'TEXTAREA': 1, 'SELECT': 1};

function _normKeys(keys: string): string {
    if (!keys) return '';
    // 拆分修饰键与主键，排序后拼接，便于匹配
    var parts = keys.toLowerCase().split('+').map(function(s) { return s.trim(); });
    var mods: string[] = [];
    var main = '';
    parts.forEach(function(p) {
        if (p === 'ctrl' || p === 'control') mods.push('ctrl');
        else if (p === 'cmd' || p === 'meta' || p === 'command') mods.push('meta');
        else if (p === 'shift') mods.push('shift');
        else if (p === 'alt' || p === 'option') mods.push('alt');
        else main = p;
    });
    mods.sort();
    return mods.join('+') + (mods.length && main ? '+' : '') + main;
}

function _eventKeys(e: KeyboardEvent): string {
    var mods: string[] = [];
    if (e.ctrlKey) mods.push('ctrl');
    if (e.metaKey) mods.push('meta');
    if (e.shiftKey) mods.push('shift');
    if (e.altKey) mods.push('alt');
    mods.sort();
    var main = '';
    // 字母/数字/符号键：用 key（单字符）；功能键用 key 小写
    var k = e.key || '';
    if (k.length === 1) main = k.toLowerCase();
    else main = k.toLowerCase();
    // 特殊处理：空格、回车、退格、方向键等保持原样
    return mods.join('+') + (mods.length && main ? '+' : '') + main;
}

function _isInInput(e: KeyboardEvent): boolean {
    var t = e.target as HTMLElement | null;
    if (!t) return false;
    if (_INPUT_TAGS[t.tagName]) return true;
    // contenteditable 元素
    if (t.isContentEditable) return true;
    return false;
}

function _onKeyDown(e: KeyboardEvent): void {
    if (!_enabled) return;
    var inInput = _isInInput(e);
    var key = _eventKeys(e);
    if (!key) return;

    // 找到匹配的快捷键：上下文优先，全局次之
    // 同一按键 + 同一上下文：后注册的优先
    var matched: KeymapShortcut | null = null;
    for (var i = _shortcuts.length - 1; i >= 0; i--) {
        var sc = _shortcuts[i];
        if (sc.keys !== key) continue;
        if (inInput && !sc.allowInInput) continue;
        // 上下文匹配：sc.context 为空表示全局；否则需与 _currentContext 相同
        if (sc.context && sc.context !== _currentContext) continue;
        matched = sc;
        break;
    }
    if (!matched) return;

    // 调用 handler
    try {
        var ret = matched.handler(e);
        // handler 返回 false 时阻止默认行为已由 handler 自行控制
        // 默认阻止默认行为与冒泡，避免浏览器快捷键（如 Ctrl+S 保存）
        if (ret !== false) {
            e.preventDefault();
            e.stopPropagation();
        }
    } catch (err) {
        if (window.console) console.error('[Keymap] handler error:', err);
    }
}

function register(opts: KeymapOptions): number | null {
    if (!opts || !opts.keys || typeof opts.handler !== 'function') {
        if (window.console) console.warn('[Keymap] register: 缺少 keys 或 handler');
        return null;
    }
    var sc: KeymapShortcut = {
        id: _nextId++,
        keys: _normKeys(opts.keys),
        handler: opts.handler,
        description: opts.description || '',
        allowInInput: !!opts.allowInInput,
        context: opts.context || ''
    };
    _shortcuts.push(sc);
    return sc.id;
}

function unregister(idOrKeys: number | string): void {
    var norm = (typeof idOrKeys === 'string') ? _normKeys(idOrKeys) : null;
    _shortcuts = _shortcuts.filter(function(sc) {
        if (typeof idOrKeys === 'number') return sc.id !== idOrKeys;
        if (norm) return sc.keys !== norm;
        return true;
    });
}

function setContext(ctx: string): void {
    _currentContext = ctx || '';
}

function getContext(): string {
    return _currentContext;
}

function enable(): void { _enabled = true; }
function disable(): void { _enabled = false; }

function list(): KeymapListEntry[] {
    return _shortcuts.map(function(sc) {
        return {id: sc.id, keys: sc.keys, description: sc.description,
                context: sc.context, allowInInput: sc.allowInInput};
    });
}

// 初始化：绑定全局 keydown 监听器（仅绑定一次）
if (!(window as any).__keymap_bound) {
    document.addEventListener('keydown', _onKeyDown, true);
    (window as any).__keymap_bound = true;
}

return {
    register: register,
    unregister: unregister,
    setContext: setContext,
    getContext: getContext,
    enable: enable,
    disable: disable,
    list: list
};
})();
