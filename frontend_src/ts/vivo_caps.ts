/**
 * vivo_caps.ts — 外部语音转写插件（kind=asr）能力的浏览器端单一来源。
 *
 * ⚠️ 本文件是 `frontend/web/js/vivo_caps.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/vivo_caps.js`，文件名与路径不变。
 *    改这个 .ts → 跑 frontend_src\build_ts.bat → 手动重启服务。
 *
 * ★ 本文件**不认具体插件**：能力从 `/api/plugin/status` 里按 `plugins[].kind === 'asr'`
 *   找到第一个可用插件，再取 `capabilities[<id>]`。装/换 ASR 插件，前端零改动。
 *   `global.VivoCaps` 是历史别名（55 处调用点仍用它），新代码请用 `global.AsrCaps`。
 *
 * 语言能力由后端按插件 `langs --json` 实测下发，因此插件新增语种时前端零改动；
 * 下面 FALLBACK_* 仅在后端尚未响应/请求失败时兜底，保证 UI 不空、不错。
 *
 * 用法（所有播放器与加工坊共用，避免各自维护一份会过期的语言表）：
 *   AsrCaps.load(function (caps) { if (!caps) return; ... });  // 幂等，合并并发请求
 *   AsrCaps.available()        // 插件是否可用
 *   AsrCaps.allows('ru')       // 该源语种是否可用（''/'auto' 恒 true）
 *   AsrCaps.languages()        // 可用源语种内部码数组
 *   AsrCaps.hint()             // 引擎能力提示文案
 *   AsrCaps.pluginId()         // 当前生效的插件 id（无则空串）
 */

/** 外部 ASR 插件能力对象（后端 /api/plugin/status 下发，字段为宽松结构）。 */
interface AsrCapsObject {
    available?: boolean;
    hint?: string;
    source_languages?: string[];
    engines?: Array<{
        id?: string;
        name?: string;
        languages_text?: string;
        login_required?: boolean;
    }>;
    [key: string]: unknown;
}

/** AsrCaps 对外暴露的接口。 */
interface AsrCapsApi {
    load(cb?: ((caps: AsrCapsObject | null) => void) | null): void;
    available(): boolean;
    allows(lang?: string | null): boolean;
    languages(): string[];
    hint(): string;
    engineSummary(): string;
    pluginId(): string;
    reset(): void;
}

(function (global: any) {
    'use strict';

    // 兜底：插件能力尚未响应时的保守语言表（不依赖任何插件的具体能力）
    var FALLBACK_LANGS: string[] = ['zh', 'en', 'ja', 'ko', 'ru', 'fr', 'de', 'es', 'th'];
    var FALLBACK_HINT: string = '语音转写插件未就绪：默认按中/英识别；'
        + '安装并启用插件后可获得日/韩等更多语种。';

    var _caps: AsrCapsObject | null = null;        // 已就绪的能力对象（null = 插件不可用/未知）
    var _pluginId: string = '';                     // 能力来自哪个插件（供调试/调试面板）
    var _state: 'idle' | 'loading' | 'done' | 'failed' = 'idle';  // 状态机
    var _waiters: Array<(caps: AsrCapsObject | null) => void> = [];  // 并发等待队列

    function _finish(caps: AsrCapsObject | null): void {
        _caps = caps;
        _state = caps ? 'done' : 'failed';
        var queue = _waiters;
        _waiters = [];
        for (var i = 0; i < queue.length; i++) {
            try { queue[i](_caps); } catch (e) { /* 单个回调异常不影响其它 */ }
        }
    }

    /** 拉取能力（幂等）：cb 在就绪后回调，caps 为 null 表示插件不可用。 */
    function load(cb?: ((caps: AsrCapsObject | null) => void) | null): void {
        if (cb) {
            if (_state === 'done' || _state === 'failed') { cb(_caps); return; }
            _waiters.push(cb);
        }
        if (_state === 'loading') return;
        _state = 'loading';
        try {
            fetch('/api/plugin/status', { credentials: 'same-origin' })
                .then(function (r: Response) { return r.json(); })
                .then(function (data: any) {
                    var plugins: any[] = (data && data.plugins) || [];
                    var caps: any = (data && data.capabilities) || {};
                    var found: AsrCapsObject | null = null;
                    _pluginId = '';
                    for (var i = 0; i < plugins.length; i++) {
                        var p = plugins[i];
                        if (!p || p.kind !== 'asr') continue;
                        var c = caps[p.id];
                        if (c && c.available) { found = c; _pluginId = p.id; break; }
                    }
                    _finish(found);
                })
                .catch(function () { _finish(null); });
        } catch (e) {
            _finish(null);
        }
    }

    function available(): boolean { return !!_caps; }

    function pluginId(): string { return _pluginId; }

    function languages(): string[] {
        return (_caps && _caps.source_languages) || FALLBACK_LANGS;
    }

    function allows(lang?: string | null): boolean {
        var code = (lang || '').toString().trim().toLowerCase();
        if (!code || code === 'auto') return true;
        return languages().indexOf(code) >= 0;
    }

    function hint(): string {
        return (_caps && _caps.hint) || FALLBACK_HINT;
    }

    /** 引擎能力摘要（插件管理页/中心页文案），格式如「中/英（文件引擎，免登录）· …」。 */
    function engineSummary(): string {
        var engs = (_caps && _caps.engines) || [];
        if (!engs.length) {
            return '（插件未就绪，暂无引擎信息）';
        }
        var parts: string[] = [];
        for (var i = 0; i < engs.length; i++) {
            var e = engs[i] || {};
            parts.push((e.languages_text || '') + '（' + (e.name || e.id) +
                (e.login_required ? '，需登录' : '，免登录') + '）');
        }
        return parts.join(' · ');
    }

    var api: AsrCapsApi = {
        load: load,
        available: available,
        allows: allows,
        languages: languages,
        hint: hint,
        engineSummary: engineSummary,
        pluginId: pluginId,
        reset: function (): void { _caps = null; _pluginId = ''; _state = 'idle'; _waiters = []; }
    };

    global.AsrCaps = api;      // 通用名（新代码用这个）
    global.VivoCaps = api;     // 历史别名：55 处既有调用点仍按此名访问
})(window);
