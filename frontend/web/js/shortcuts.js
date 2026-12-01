/**
 * 全局快捷键管理器（ShortcutManager）
 *
 * ⚠️ 本文件是 `frontend/web/js/shortcuts.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/shortcuts.js`，文件名/路径不变。
 *    改 .ts → 跑 frontend_src\build_ts.bat → 手动重启服务。
 *    逻辑与原 .js 100% 等价（token 级），仅做最小类型标注。
 *
 * 迁移注意：
 *  - `window.ShortcutManager` / `window.shortcutManager` 是既有全局出口，
 *    已在 globals.d.ts 中登记，**不得改名**。
 *  - 原文件中的 `key = key`（两处）是历史遗留的空操作分支，token 级等价
 *    要求必须原样保留，不能"优化"掉。
 *  - `normalizeKey` 返回 string，用 Object.entries 迭代 `this.shortcuts` 时
 *    键为 string，无需额外断言。
 */
class ShortcutManager {
    constructor() {
        this.shortcuts = {};
        this.currentContext = 'global';
        this.isMac = navigator.platform.toUpperCase().indexOf('MAC') >= 0;
        this.modKey = this.isMac ? 'Meta' : 'Control';
        this.modLabel = this.isMac ? 'Cmd' : 'Ctrl';
        this.helpPanel = null;
        this.isHelpVisible = false;
        this.initHelpPanel();
        this.initSettings();
        this.bindGlobalHandler();
    }
    register(context, key, handler, description) {
        if (!this.shortcuts[context]) {
            this.shortcuts[context] = {};
        }
        const normalizedKey = this.normalizeKey(key);
        this.shortcuts[context][normalizedKey] = {
            handler: handler,
            description: description || '',
            originalKey: key
        };
    }
    unregister(context, key) {
        if (this.shortcuts[context]) {
            const normalizedKey = this.normalizeKey(key);
            delete this.shortcuts[context][normalizedKey];
        }
    }
    setContext(context) {
        this.currentContext = context;
    }
    normalizeKey(key) {
        return key.replace(/(?:ctrl|cmd)/gi, this.modKey).toLowerCase();
    }
    getKeyLabel(key) {
        const map = {
            'meta': this.modLabel,
            'control': 'Ctrl',
            'shift': 'Shift',
            'alt': 'Alt',
            'enter': 'Enter',
            'space': 'Space',
            'escape': 'Esc',
            'tab': 'Tab',
            'backspace': 'Backspace',
            'delete': 'Delete',
            'arrowleft': '←',
            'arrowright': '→',
            'arrowup': '↑',
            'arrowdown': '↓',
            'home': 'Home',
            'end': 'End',
            'pageup': 'PgUp',
            'pagedown': 'PgDn'
        };
        const parts = key.toLowerCase().split('+').map(p => p.trim());
        return parts.map(p => map[p] || p.toUpperCase()).join(' + ');
    }
    getKeyParts(key) {
        return key.toLowerCase().split('+').map(p => p.trim());
    }
    isInputElement(target) {
        const tagName = target.tagName.toLowerCase();
        const inputTypes = ['text', 'search', 'password', 'email', 'number', 'tel', 'url'];
        return (tagName === 'input' && inputTypes.includes(target.type)) ||
            tagName === 'textarea' ||
            tagName === 'select' ||
            target.isContentEditable;
    }
    bindGlobalHandler() {
        document.addEventListener('keydown', (event) => {
            const keyParts = [];
            if (event.ctrlKey || event.metaKey)
                keyParts.push(this.modKey);
            if (event.shiftKey)
                keyParts.push('shift');
            if (event.altKey)
                keyParts.push('alt');
            let key = event.key.toLowerCase();
            if (key === ' ' || key === 'spacebar')
                key = 'space';
            if (key.startsWith('arrow'))
                key = key;
            else if (key.length > 1 && !['ctrl', 'meta', 'shift', 'alt'].includes(key)) {
                key = key;
            }
            keyParts.push(key);
            const normalizedKey = keyParts.join('+');
            if (this.isInputElement(event.target)) {
                if (normalizedKey === this.normalizeKey('ctrl+k') || normalizedKey === this.normalizeKey('cmd+k')) {
                    event.preventDefault();
                    this.executeHandler('global', normalizedKey);
                }
                return;
            }
            if (key === '?' && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
                event.preventDefault();
                this.toggleHelp();
                return;
            }
            if (this.executeHandler(this.currentContext, normalizedKey)) {
                event.preventDefault();
                return;
            }
            if (this.executeHandler('global', normalizedKey)) {
                event.preventDefault();
            }
        });
    }
    executeHandler(context, key) {
        if (this.shortcuts[context] && this.shortcuts[context][key]) {
            const shortcut = this.shortcuts[context][key];
            shortcut.handler();
            return true;
        }
        return false;
    }
    initHelpPanel() {
        this.helpPanel = document.createElement('div');
        this.helpPanel.className = 'shortcut-help-overlay';
        this.helpPanel.innerHTML = `
            <div class="shortcut-help-panel">
                <div class="shortcut-help-header">
                    <h2>快捷键帮助</h2>
                    <button class="shortcut-help-close" type="button">&times;</button>
                </div>
                <div class="shortcut-help-content" id="shortcut-help-content"></div>
                <div class="shortcut-help-footer">
                    按 <span class="shortcut-key">?</span> 关闭帮助面板
                </div>
            </div>
        `;
        document.body.appendChild(this.helpPanel);
        const closeBtn = this.helpPanel.querySelector('.shortcut-help-close');
        closeBtn.addEventListener('click', () => this.hideHelp());
        this.helpPanel.addEventListener('click', (e) => {
            if (e.target === this.helpPanel)
                this.hideHelp();
        });
    }
    showHelp() {
        const content = this.helpPanel.querySelector('#shortcut-help-content');
        content.innerHTML = this.generateHelpContent();
        this.helpPanel.classList.add('active');
        this.isHelpVisible = true;
    }
    hideHelp() {
        this.helpPanel.classList.remove('active');
        this.isHelpVisible = false;
    }
    toggleHelp() {
        if (this.isHelpVisible) {
            this.hideHelp();
        }
        else {
            this.showHelp();
        }
    }
    generateHelpContent() {
        let html = '';
        const globalShortcuts = this.shortcuts['global'] || {};
        if (Object.keys(globalShortcuts).length > 0) {
            html += '<div class="shortcut-help-section">';
            html += '<h3>通用快捷键</h3>';
            html += '<div class="shortcut-help-list">';
            for (const key in globalShortcuts) {
                html += this.generateHelpItem(key, globalShortcuts[key]);
            }
            html += '</div></div>';
        }
        const contexts = ['player', 'reader', 'file', 'music'];
        const contextNames = {
            'player': '播放器',
            'reader': '阅读器',
            'file': '文件管理器',
            'music': '音乐播放器'
        };
        for (const context of contexts) {
            const contextShortcuts = this.shortcuts[context] || {};
            if (Object.keys(contextShortcuts).length > 0) {
                html += '<div class="shortcut-help-section">';
                html += `<h3>${contextNames[context]}快捷键</h3>`;
                html += '<div class="shortcut-help-list">';
                for (const key in contextShortcuts) {
                    html += this.generateHelpItem(key, contextShortcuts[key]);
                }
                html += '</div></div>';
            }
        }
        return html;
    }
    generateHelpItem(key, shortcut) {
        const keyParts = this.getKeyParts(key);
        let keysHtml = '';
        for (const part of keyParts) {
            const label = {
                'meta': this.modLabel,
                'control': 'Ctrl',
                'shift': 'Shift',
                'alt': 'Alt',
                'enter': 'Enter',
                'space': 'Space',
                'escape': 'Esc',
                'backspace': 'Backspace',
                'delete': 'Delete',
                'arrowleft': '←',
                'arrowright': '→',
                'arrowup': '↑',
                'arrowdown': '↓'
            }[part] || part.toUpperCase();
            keysHtml += `<span class="shortcut-key">${label}</span>`;
        }
        return `
            <div class="shortcut-help-item">
                <span class="shortcut-help-desc">${shortcut.description}</span>
                <span class="shortcut-help-keys">${keysHtml}</span>
            </div>
        `;
    }
    initSettings() {
        this.settings = this.loadSettings();
    }
    loadSettings() {
        try {
            const saved = localStorage.getItem('pycloud_shortcuts');
            return saved ? JSON.parse(saved) : {};
        }
        catch {
            return {};
        }
    }
    saveSettings() {
        try {
            localStorage.setItem('pycloud_shortcuts', JSON.stringify(this.settings));
        }
        catch {
            console.error('Failed to save shortcut settings');
        }
    }
    getShortcutsForContext(context) {
        return this.shortcuts[context] || {};
    }
    getAllShortcuts() {
        return this.shortcuts;
    }
    getContextName(context) {
        const names = {
            'global': '通用',
            'player': '播放器',
            'reader': '阅读器',
            'file': '文件管理器',
            'music': '音乐播放器'
        };
        return names[context] || context;
    }
}
window.ShortcutManager = ShortcutManager;
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
        window.shortcutManager = new ShortcutManager();
    });
}
else {
    window.shortcutManager = new ShortcutManager();
}
