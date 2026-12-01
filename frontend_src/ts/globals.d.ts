/**
 * globals.d.ts — pcloud 前端全局符号契约（手工维护，唯一事实源）
 *
 * ⚠️ 纪律（务必遵守）：
 *   1. 本文件描述的是「运行时真实挂在 window 上的符号」。**名字一个字都不能改**
 *      —— `window._csrfHeaders` 这类名字是运行期契约，改名即全站崩。
 *   2. 迁移某文件时，必须把它的 `window.X = ...` 出口登记到此处。
 *   3. 类型先求「够用」，不必一次精确（S1 阶段可用 any/unknown，逐批在 S2 收紧）。
 *   4. 与 globals.generated.d.ts（机器草案）冲突时，以本文件为准。
 *   5. 结尾必须有 `export {}` —— 否则本文件退化成「脚本全局」而非「全局合并」，
 *      所有 declare 都不会被其它模块看见。
 *
 * 数据来源（已实读源码核对）：
 *   - 586 个 window.* 赋值（去重）＋跨文件「依赖：」注释：
 *       ai_proofread.js:10  「依赖：mtxt_reader.js 的 _state、_csrfHeaders、_toast、
 *                            _renderContent、_loadProofHistory、_refreshCurrentStats」
 *       hotword_manage.js:4 「复用 mtxt_workshop.js 的 toast() 和 _csrfHeaders()」
 *       knowledge_base.js:4 同上
 *   - 原生壳桥：PcloudJsBridge.kt:18-66（@JavascriptInterface ×4）
 *               MainActivity.kt:85（addJavascriptInterface(jsBridge,"PcloudApp")）
 *               MainActivity.kt:88-104（PcloudAppCallbacks.onProgressUpdate 转发）
 *
 * ⚠️ 关键更正（推翻架构师 §5.1 草案）：`window._csrfHeaders` 是**函数**
 *    （`window._csrfHeaders() => {'X-CSRF-Token': token} | {}`），**不是** Record<string,string>
 *    对象。定义处：csrf_guard.js:119-123 + mtxt_reader.js:1829 + mtxt_workshop.js:28。
 *    调用点一致为 `window._csrfHeaders()`（ai_proofread.js:32、hotword_manage.js:25、
 *    knowledge_base.js:16、mtxt_audio_fx.js:57、mtxt_reader_settings.js:43、
 *    mtxt/stream_sentence.js:70-71）。声明成对象会导致编译期类型错、运行期把函数当对象用。
 */

// ==================================================================
// 【原生壳桥接类型】—— 锁屏控制（MediaSession）方案 A 的前提
// 依据：PcloudJsBridge.kt:18-66 / MainActivity.kt:85,88-104
// JS 侧经 `window.PcloudApp` 调原生；原生经 `window.PcloudAppCallbacks` 回调 JS。
// currentTime / duration 单位均为**秒**（Kotlin 侧 *1000 转毫秒）。
// ==================================================================

/** `window.PcloudApp` —— 原生注入的 JS 桥（addJavascriptInterface 名 = "PcloudApp"）。 */
interface PcloudAppBridge {
    /**
     * 通知原生播放视频。json = JSON.stringify({videoPath, title?, poster?,
     * subtitleUrl?, startTime?, headers?})（PcloudJsBridge.kt:19-42 解析）。
     */
    playVideo(json: string): void;
    /** 上报播放进度（秒）。PcloudJsBridge.kt:45-52。 */
    saveProgress(videoPath: string, currentTime: number, duration: number, isFinished: boolean): void;
    /** 请求关闭原生播放器。PcloudJsBridge.kt:55-57。 */
    closePlayer(): void;
    /** 取 App 信息（返回 JSON 字符串：{app,version,platform}）。PcloudJsBridge.kt:60-66。 */
    getAppInfo(): string;
}

/** `window.PcloudAppCallbacks` —— 原生 → Web 的回调容器（MainActivity.kt:88-104）。 */
interface PcloudAppCallbacks {
    /** 原生播放器退出时回调；参数单位为秒。 */
    onProgressUpdate?(
        videoPath: string,
        currentTime: number,
        duration: number,
        isFinished: boolean
    ): void;
}

// ==================================================================
// 【全局合并】—— 所有挂 window 的符号在此声明
// ==================================================================
declare global {
    // ---------------- 原生壳桥（可选：纯浏览器环境不存在，必须做存在性探测） ----------------
    interface Window {
        PcloudApp?: PcloudAppBridge;
        PcloudAppCallbacks?: PcloudAppCallbacks;
        /**
         * shortcuts.ts 出口（`shortcuts.js:284`）。
         * 这里只增补 `Window` 成员类型；顶层标识符 `ShortcutManager` 由
         * `shortcuts.ts` 内的 `class` 声明自身提供（`module:"none"` 共享 script 作用域），
         * 因此**不**在 `declare global` 里写 `var ShortcutManager`（会 TS2300 重复声明）。
         */
        ShortcutManager?: new () => {
            register(context: string, key: string, handler: () => void, description?: string): void;
            unregister(context: string, key: string): void;
            setContext(context: string): void;
            normalizeKey(key: string): string;
            getKeyLabel(key: string): string;
            getKeyParts(key: string): string[];
            isInputElement(target: EventTarget | null): boolean;
            executeHandler(context: string, key: string): boolean;
            showHelp(): void;
            hideHelp(): void;
            toggleHelp(): void;
            generateHelpContent(): string;
            getShortcutsForContext(context: string): Record<string, unknown>;
            getAllShortcuts(): Record<string, unknown>;
            getContextName(context: string): string;
        };
        shortcutManager?: {
            setContext(context: string): void;
            register(context: string, key: string, handler: () => void, description?: string): void;
            unregister(context: string, key: string): void;
            executeHandler(context: string, key: string): boolean;
            getShortcutsForContext(context: string): Record<string, unknown>;
            getAllShortcuts(): Record<string, unknown>;
            getContextName(context: string): string;
        };

        // ---------------- 【T1 第 4 批：login_inline.ts 出口的 Window 形态】 ----------------
        /**
         * 上述 5 个 login 页符号的 **`Window` 形态**。
         * 其顶层 `var` 形态由 `login_inline.ts` 自身声明提供（见下方对该 5 个符号的注记），
         * 此处只补齐 `Window.X`（`window.X = ...` / `window.X?.foo()` 形态）——
         * 两种形态是不同的声明合并目标，缺一不可。
         */
        /** recaptcha 客户端（外部注入；`interface Window` 形态）。 */
        grecaptcha?: {
            render(container: string | HTMLElement, params: {
                sitekey: string;
                theme?: string;
            }): number;
            getResponse(optWidgetId?: number): string;
            reset(optWidgetId?: number): void;
        };
        /** `login_inline.ts:6` 顶层 var 出口。验证码 site key（由 login.html 内联脚本赋值）。 */
        _captchaSiteKey?: string | null;
        /** `login_inline.ts:7` 顶层 var 出口。`grecaptcha.render` 返回的 widget id。 */
        _captchaId?: number | null;
        /** `login_inline.ts:8` 顶层 var 出口。CSRF token 串（login.html:292 读取）。 */
        _csrfToken?: string;
        /** `login_inline.ts:9` 顶层 function 出口。recaptcha `onload` 回调。 */
        _onCaptchaReady?(): void;
        /** `login_inline.ts:17` 顶层 function 出口。返回 `_csrfToken`。 */
        getCsrfToken?(): string;

        // ---------------- 【T1 第 5 批出口登记：Window 形态】 ----------------
        // 纪律同前：只补 `Window.X`（裸标识符形态由各自 .ts 的顶层声明提供，
        // 或在下方以 `var`/`function` 显式登记），两种形态缺一不可。

        /**
         * 主题切换（`layout.html:207` 内联 `<script>` 内**顶层 function**）。
         * `aurora_interactive.ts:183/185` 以 `window.toggleTheme` 读写（包装平滑过渡）。
         * ⚠️ 必须补 `Window.toggleTheme`：它由模板内联脚本的顶层 `function` 提供
         *    （不在任何 .ts 里），故 `var` 侧**不存在**于本工程 TS 视图，
         *    此处仅登记 `Window` 形态即可满足 `window.toggleTheme` 访问。
         */
        toggleTheme?(): void;

        /**
         * image_viewer.ts 出口的 8 个 lightbox 函数（`Window` 形态）。
         * 其**裸标识符形态**见下方 `function openLightbox/...` 登记——
         * 因为 `window.X = function(){...}` 赋值**不产生顶层标识符**，
         * 同文件内以裸名自引用（`lightboxNav(-1)`、`closeLightbox()`）需要 `function` 声明。
         * 模板侧 `layout.html:174-179` 内联 `onclick` 亦以裸标识符调用。
         */
        openLightbox?(images: string[], index?: number): void;
        closeLightbox?(): void;
        lightboxNav?(direction: number): void;
        lightboxZoomIn?(): void;
        lightboxZoomOut?(): void;
        lightboxZoomReset?(): void;
        lightboxRotate?(): void;
        lightboxDownload?(): void;

        /**
         * knowledge_base.ts 出口的 4 个函数（`Window` 形态）。
         * 它们是**赋值表达式**产生的 window 成员（源码 `window.loadKnowledge = ...`），
         * **不是**顶层 `function` 声明 → `var` 侧由下方 `function loadKnowledge` 补齐
         * （同文件内 `loadKnowledge()` 裸引用需要它），`Window` 侧由此处提供。
         */
        loadKnowledge?(): void;
        knowledgeToHotword?(id: any, word: string): void;
        toggleKnowledge?(id: any, enabled: any): void;
        deleteKnowledge?(id: any): void;

        /**
         * `_mtxtToast`（mtxt_workshop 出口）—— `knowledge_base.ts:26` 以
         * `typeof window._mtxtToast === 'function'` 探测后调用（类型为可选）。
         */
        _mtxtToast?(msg: string, type?: string): void;

        /**
         * `auroraToast` 的 `Window` 形态（3 参数）。
         * 定义：`aurora_interactive.js:121` `window.auroraToast = function(msg, type, duration)`。
         * ⚠️ 与顶层 `function auroraToast(msg, type?, duration?)` 是**不同的声明合并目标**：
         *    顶层形态服务裸标识符调用点（books_manage.js:65 等），`Window` 形态服务
         *    `window.auroraToast(...)` 调用点（ai_proofread.js:41、mtxt_reader.js:71）。
         */
        auroraToast?(msg: string, type?: string, duration?: number): void;

        // ---------------- 【v4 loader 修复：去重运行期哨兵】 ----------------
        /**
         * `player_pc_inline.ts:33` 与 `player_source_inline.ts:35` 的
         * 「已加载则跳过」运行期哨兵标志（`window._xxxModulesLoaded`）。
         * 二者都是**赋值表达式**产生的 window 成员（`window.X = true`），
         * 源码以 `window.` 前缀读写 → 只需登记 `Window` 形态，无裸标识符引用。
         * 类型 `boolean | undefined`：首次访问时为 undefined（须由本 loader 赋 true）。
         */
        _playerPcModulesLoaded?: boolean;
        _sourcePcModulesLoaded?: boolean;
    
        // ==================================================================
        // 【T4-B 域间共享符号补登记：Window 形态】
        // 来源：6 个分池 tsc 实测的 TS2339/TS2551（属性不存在于 Window）。
        // 这些符号运行期由其它域/模板内联脚本挂到 window；分池编译看不到定义，
        // 故在此登记为可选 any 成员。
        // ==================================================================
        AudioFXEngine?: any;
        MtxtAudioFx?: any;
        MtxtReaderSettings?: any;
        RVideoSplit?: any;
        ReaderTTS?: any;
        SourceEpisodes?: any;
        StreamClient?: any;
        StreamDialog?: any;
        WebRTCPlayer?: any;
        XgHelper?: any;
        XgPlayerHelper?: any;
        __proofKeymapsRegistered?: any;
        __readerGo?: any;
        __readerState?: any;
        _aiDetailAccept?: any;
        _aiDetailIgnore?: any;
        _aiEditSave?: any;
        _aiReviewAccept?: any;
        _aiReviewAcceptAll?: any;
        _aiReviewClose?: any;
        _aiReviewDismiss?: any;
        _aiReviewEdit?: any;
        _aiReviewUndo?: any;
        _libSelectAll?: any;
        _loadSavedAiResult?: any;
        _locateHistorySentence?: any;
        _pluginPost?: any;
        _pluginToast?: any;
        _reader_getSentenceCtx?: any;
        _reader_getState?: any;
        _reader_reload?: any;
        _undoAiHistory?: any;
        applyAudioPreset?: any;
        armBack?: any;
        armCloseMenu?: any;
        armCloseSheet?: any;
        armNextEp?: any;
        armOpenMenu?: any;
        armOpenSheet?: any;
        armPlay?: any;
        armPrevEp?: any;
        armRetry?: any;
        armSeekDragEnd?: any;
        armSeekDragStart?: any;
        armSeekPct?: any;
        armSeekRel?: any;
        armSetSpeed?: any;
        armSpeedCycle?: any;
        armToggleHud?: any;
        arsmCreate?: any;
        arsmMerge?: any;
        arsmRetry?: any;
        arsmScan?: any;
        batchAiProofread?: any;
        bookFirstEpisode?: any;
        bookLastEpisode?: any;
        bookNextEpisode?: any;
        bookPrevEpisode?: any;
        cancelTask?: any;
        changeZoom?: any;
        clearOutputDir?: any;
        closeAudioMenu?: any;
        closeComicChapters?: any;
        closeCompareModal?: any;
        closeEditPop?: any;
        closeFilePicker?: any;
        closeLibraryQuick?: any;
        closeReplaceModal?: any;
        closeSuperResMenu?: any;
        comicFullscreenDiag?: any;
        confirmFilePicker?: any;
        ctxAddAnnotation?: any;
        ctxAddBookmark?: any;
        ctxAddClip?: any;
        ctxProofEdit?: any;
        ctxRecognizeAgain?: any;
        ctxStreamRecognize?: any;
        ctxT2sSentence?: any;
        ctxToggleHighlight?: any;
        currentPage?: any;
        currentVideoPath?: any;
        deleteAnnotation?: any;
        deleteBookmark?: any;
        deleteClip?: any;
        deleteHotword?: any;
        deleteTask?: any;
        downloadCustomRepo?: any;
        downloadCustomUrl?: any;
        downloadMtxt?: any;
        editHotword?: any;
        executeReplaceAll?: any;
        filterFileList?: any;
        hideComicMenu?: any;
        initSuperResSettings?: any;
        io?: any;
        jumpToComicPage?: any;
        loadArsmBooks?: any;
        loadConcurrency?: any;
        loadHotwords?: any;
        loadLibrary?: any;
        loadPluginStatus?: any;
        loadTaskList?: any;
        loadVivoAccount?: any;
        mergeSelectedParagraphs?: any;
        mtxtReaderBack?: any;
        onContentTap?: any;
        onEngineChange?: any;
        onParagraphCheckChange?: any;
        onSentenceClick?: any;
        onSentenceContext?: any;
        onSentenceDblClick?: any;
        openArsmDirPicker?: any;
        openComicChapters?: any;
        openCompareModal?: any;
        openFilePicker?: any;
        openLibraryQuick?: any;
        openMtxtWorkshop?: any;
        openOutputDirPicker?: any;
        openReplaceModal?: any;
        openSuperResPhone?: any;
        playCurrentEditingSentence?: any;
        previewRecognize?: any;
        probeVivo?: any;
        proofSave?: any;
        proofT2sInEdit?: any;
        proofT2sSentence?: any;
        proofUndo?: any;
        quickReplaceMemHit?: any;
        reopenAiReviewDialog?: any;
        resegmentCurrentChapter?: any;
        resetAudioFx?: any;
        retryAllFailed?: any;
        retryTask?: any;
        saveConcurrency?: any;
        saveHotword?: any;
        saveSentenceEdit?: any;
        saveSuperResSettings?: any;
        scrollToPage?: any;
        seekRel?: any;
        seekTo?: any;
        seekToMs?: any;
        selectAllLibrary?: any;
        setFxReverb?: any;
        setPlaySpeed?: any;
        setVolume?: any;
        showHotwordEditor?: any;
        splitAtCursor?: any;
        startAiProofread?: any;
        startSuperRes?: any;
        stopSuperRes?: any;
        submitTask?: any;
        switchMtxtTab?: any;
        switchNoteTab?: any;
        switchSettingTab?: any;
        switchToBook?: any;
        syncComicFullscreenUi?: any;
        toggleAdvancedSettings?: any;
        toggleAudioMenu?: any;
        toggleComicFullscreen?: any;
        toggleComicImmersive?: any;
        toggleFxBypass?: any;
        toggleHotword?: any;
        toggleLibSelect?: any;
        togglePlay?: any;
        toggleProofMode?: any;
        toggleQueuePause?: any;
        toggleSidebar?: any;
        toggleSuperResMenu?: any;
        updateFxGEQ?: any;
        updateFxParam?: any;
        updateFxWet?: any;
        vivoAccountStatus?: any;
        vivoLogin?: any;
        vivoLogout?: any;
}

    // ---------------- 【Top 1-10】按赋值/引用频次降序 ----------------

    /**
     * Top-1（9 个文件引用）。**函数**：返回 CSRF 请求头集合（无 token 时为空对象）。
     * 定义：csrf_guard.js:119-123（兜底）/ mtxt_reader.js:1829 / mtxt_workshop.js:28。
     * 调用：`window._csrfHeaders()`（跨文件「依赖：」注释明确列出）。
     */
    function _csrfHeaders(): Record<string, string>;

    /** 惰性取 CSRF token（csrf_guard.js:124 `window._ensureCsrfToken = ensureToken`）。 */
    function _ensureCsrfToken(): Promise<string>;

    /** 6 处赋值。PC 播放器实例（xgplayer 或自研），形状随播放器实现变化。 */
    var _playerInstance: any;

    /** 5 处赋值。重渲染当前内容（阅读器/工坊共用）。 */
    function _renderContent(...args: any[]): void;

    /** 5 处赋值。刷新当前统计（mtxt 阅读器）。 */
    function _refreshCurrentStats(...args: any[]): void;

    /** 5 处赋值。加载校对历史（mtxt 阅读器）。 */
    function _loadProofHistory(...args: any[]): void;

    /** 4 处赋值。切换滤镜菜单。 */
    function toggleFilterMenu(...args: any[]): void;

    /** 4 处赋值。切换滤镜 Tab。 */
    function switchFilterTab(...args: any[]): void;

    /** 4 处赋值。关闭滤镜菜单。 */
    function closeFilterMenu(...args: any[]): void;

    /** 4 处赋值。句子激活回调（mtxt 阅读器 ↔ 音频链路）。 */
    function _onSentenceActivated(...args: any[]): void;

    /** mtxt 阅读器全局状态（ai_proofread.js:10 明写依赖）。 */
    var _state: any;

    // ---------------- 【Top 11-20】按注释契约 + 高频使用列 ----------------

    /** 全局 toast（mtxt_workshop.js 定义；hotword_manage.js:4 / knowledge_base.js:4 明写复用）。 */
    function toast(msg: string, type?: string, duration?: number): void;

    /** 全局轻提示（多文件复用，与 toast 并存）。 */
    function _toast(msg: string, type?: string): void;

    /** 滤镜管线（filter/runtime.js 顶层自执行补丁读取，filter.js:8）。 */
    var ACESPipeline: any;

    /** 滤镜模块总入口（filter.js:43 `if (window.FilterModule) return;`）。 */
    var FilterModule: any;

    /** vivo 插件能力单一来源（vivo_caps.ts 出口；T0 样板）。 */
    var VivoCaps: {
        load(cb?: ((caps: any) => void) | null): void;
        available(): boolean;
        allows(lang?: string | null): boolean;
        languages(): string[];
        hint(): string;
        engineSummary(): string;
        /** 当前生效的外部 ASR 插件 id（无则空串）。 */
        pluginId(): string;
        reset(): void;
    };
    /** 同一个能力探测对象的通用名（新代码用它；VivoCaps 为历史别名）。 */
    var AsrCaps: typeof VivoCaps;

    /** 全局通知/弹窗容器（多文件复用）。 */
    var PcloudToast: any;

    /** 播放器进度恢复契约：是否续播（后端 continue_watch 标志，AGENTS.md 第四节第 6 条）。 */
    var _continueWatch: boolean;

    /** 跨域信令/WebRTC 用的当前媒体对象（播放器族共用）。 */
    var _currentMedia: any;

    /** 当前登录用户名（多页面顶栏/埋点用）。 */
    var CURRENT_USER: string;

    /** 平台能力探测结果（client_caps.js 出口，漂移降级用）。 */
    var ClientCaps: any;

    // ---------------- 【T1 首批出口登记】 ----------------
    // 纪律：迁哪个文件，就把它 export 到 window 的符号登记到此处（架构师 §2.2③）。
    // 以下 4 个由 T1 首批（utils.ts / i18n.ts / keymap.ts）产生。

    /** utils.ts:6 出口。全局工具集（getCSRFToken/ensureCSRF/showToast/handleMissingSource）。 */
    var PcloudUtils: {
        getCSRFToken(): string;
        ensureCSRF(): Promise<string>;
        showToast(msg: string, type?: string): void;
        handleMissingSource(opts: {
            kind?: string;
            api?: string;
            path?: string;
            label?: string;
            proceed?: () => void;
            refresh?: () => void;
        }): void;
    };

    /** utils.ts:107 出口（向后兼容，HTML onclick 直调）。 */
    function showToast(msg: string, type?: string): void;

    /** utils.ts:108 出口（向后兼容）。 */
    function getCSRFToken(): string;

    /** utils.ts:109 出口（向后兼容）。 */
    function ensureCSRF(): Promise<string>;

    /** utils.ts:204 出口。字幕 → WebVTT 转换（srt/ass/ssa/sub/smi）。 */
    function convertSubtitleToVtt(content: string, ext: string): string;

    /** i18n.ts:1 出口。前端中英翻译表 + setLang/t/init。 */
    var i18n: {
        lang: string;
        setLang(lang: string): void;
        t(key: string): string;
        init(): void;
    };

    /** keymap.ts:26 出口。统一快捷键管理器。 */
    var Keymap: {
        register(opts: {
            keys: string;
            handler: (e: KeyboardEvent) => any;
            description?: string;
            allowInInput?: boolean;
            context?: string;
        }): number | null;
        unregister(idOrKeys: number | string): void;
        setContext(ctx: string): void;
        getContext(): string;
        enable(): void;
        disable(): void;
        list(): Array<{
            id: number;
            keys: string;
            description: string;
            context: string;
            allowInInput: boolean;
        }>;
    };

    /**
     * ⚠️ `ShortcutManager` **不在此处用 `var` 声明** —— 原因：
     *   `module:"none"` 下所有 .ts 共享同一 script 作用域，`shortcuts.ts` 内的
     *   `class ShortcutManager` 本身就是全局标识符。若此处再 `var ShortcutManager`，
     *   会触发 TS2300「Duplicate identifier」。故只做 `interface Window` 增补
     *   （下面 `declare global` 里对 `Window` 的 `ShortcutManager` 成员），
     *   不声明顶层 `var`。
     */

    /**
     * shortcuts.js:288/291 出口 —— DOMContentLoaded 后实例化的全局单例。
     *
     * ⚠️ 既有调用方以**裸标识符**访问（非 window. 前缀）：
     *   - file.js:161/163/171/191/192/195/209/223/249/264
     *   - music_inline.js:1413/1415/...
     *   故此处**必须**提供 `var` 声明（`Window` 成员不够，裸引用解析的是全局变量）。
     * 方法集按实际调用点补齐：setContext / register / executeHandler（file.js:192）。
     * 未加载完成时可能为 undefined，调用方须自行探测。
     */
    var shortcutManager: {
        setContext(context: string): void;
        register(context: string, key: string, handler: () => void, description?: string): void;
        unregister(context: string, key: string): void;
        executeHandler(context: string, key: string): boolean;
        getShortcutsForContext(context: string): Record<string, unknown>;
        getAllShortcuts(): Record<string, unknown>;
        getContextName(context: string): string;
    };

    // ---------------- 【被 T1 首批读取的既有全局（登记以消除 TS2304/TS2339）】 ----------------

    /**
     * aurora 全站 toast（utils.ts:84 以裸标识符 read；定义在 aurora_interactive.js:121）。
     * ⚠️ T1 第 5 批更正：本符号同时有 **3 参数**实现
     *    （`aurora_interactive.js:121` `window.auroraToast = function(msg, type, duration)`）
     *    与 **2 参数**调用点（books_manage.js:65 `auroraToast(msg, type)` 等）。
     *    原声明为 2 参数，导致 `aurora_interactive.ts:146` 的 3 参数赋值触发
     *    TS2322（"Target signature provides too few arguments"）。
     *    改为 3 参数（`duration` 可选）后：赋值兼容、所有 2 参数调用点仍兼容。
     */
    function auroraToast(msg: string, type?: string, duration?: number): void;

    /** 全局确认弹窗（utils.ts:56 调用；定义在其它脚本，可能不存在 → 使用前须 typeof 探测）。 */
    function showConfirm(msg: string, onOk?: () => void, title?: string): void;

    // ---------------- 【T1 第 4 批出口登记：inline 家族】 ----------------
    // 纪律同前：迁哪个文件就登记它的全局出口。

    /**
     * recaptcha 客户端（外部脚本注入，见 `login.html:166`
     * `.../recaptcha/api.js?render=explicit&onload=_onCaptchaReady`）。
     * ⚠️ **必须登记 `var` 形态**：`login_inline.ts:30` 以**裸标识符** `grecaptcha.render(...)`
     *    引用它（不是 `window.grecaptcha`），裸引用解析的是全局变量，缺 `var` 会 TS2304。
     * ⚠️ 同时登记 `Window` 形态（下方 `interface Window`）：reCAPTCHA 把对象挂在 window 上，
     *    且 `login.html` 内联脚本以 `typeof grecaptcha !== 'undefined'` 探测 —— 两种形态都要。
     * 仅需 `render` / `getResponse` / `reset` 三个本仓库实际用到的方法（login.html:244/278/306）。
     */
    var grecaptcha: {
        render(container: string | HTMLElement, params: {
            sitekey: string;
            theme?: string;
        }): number;
        getResponse(optWidgetId?: number): string;
        reset(optWidgetId?: number): void;
    };

    /**
     * ⚠️ 以下 5 个符号（`_captchaSiteKey` / `_captchaId` / `_csrfToken` /
     *    `_onCaptchaReady` / `getCsrfToken`）**不在此处用顶层 `var` 声明** —— 原因：
     *    它们在 `login_inline.ts` 中是**顶层 `var` / `function` 声明**，在
     *    `module:"none"` 的共享 script 作用域下**本身即是全局标识符**；
     *    若此处再写 `var X` 会触发 TS2300「Duplicate identifier」。
     *    与 `ShortcutManager`（class 自声明）同理：只增补 `interface Window` 成员，
     *    不写顶层 `var`。`Window.X` 与顶层 `var X` 是**不同的声明合并目标**，
     *    这里 `var` 侧由 `login_inline.ts` 自身提供、`Window` 侧由下方 interface 提供，
     *    两侧齐备。
     */

    // ---------------- 【T1 第 5 批出口登记：裸标识符（var / function）形态】 ----------------
    // 纪律：以下符号在源码中**没有**顶层 `var`/`function` 声明（它们是
    // `window.X = function(){...}` 赋值或**别的前端文件**的顶层声明），
    // 但本批迁移的 .ts 以**裸标识符**引用它们（裸引用解析全局变量，需要 `var`/`function`），
    // 故在此补齐 —— 与 `Window.X`（见上方 interface）是**不同的声明合并目标**，缺一不可。

    /**
     * image_viewer.js 的 8 个 lightbox 函数（裸标识符形态）。
     * ⚠️ 为什么需要：源码用 `window.lightboxZoomIn = function(){...}` 形态赋值，
     *    `window.X = ...` **不产生顶层标识符**；而同文件内 `tools` 数组以裸名
     *    `lightboxZoomIn` 引用、键盘处理器以裸名 `closeLightbox()` / `lightboxNav(±1)` 调用
     *    （`image_viewer.ts:153-157, 193-195`），故必须有 `function` 声明供解析。
     * 模板 `layout.html:174-179` 内联 `onclick` 亦以裸名调用（跨 script 作用域）。
     */
    function openLightbox(images: string[], index?: number): void;
    function closeLightbox(): void;
    function lightboxNav(direction: number): void;
    function lightboxZoomIn(): void;
    function lightboxZoomOut(): void;
    function lightboxZoomReset(): void;
    function lightboxRotate(): void;
    function lightboxDownload(): void;

    /**
     * knowledge_base.ts 的 `loadKnowledge`（裸标识符形态）。
     * `window.loadKnowledge = ...` 不产生顶层标识符，但同文件 `loadKnowledge()` 裸引用
     * （`knowledge_base.ts:116/123/132`）→ 需 `function` 声明。
     * 其余 3 个（knowledgeToHotword / toggleKnowledge / deleteKnowledge）仅由模板内联
     * `onclick` 经 `window.` 前缀或全局名调用，**本工程 TS 源内无裸引用** →
     * 只登记 `Window` 形态即可。
     */
    function loadKnowledge(): void;

    /**
     * books_manage.js 的 3 个顶层 `function` 出口（跨文件依赖）。
     * 定义处：books_manage.js:40 `function booksApi` / :64 `booksShowToast` / :75 `booksEscapeHTML`
     * （均为**顶层 function 声明**，在 `module:"none"` 下天然是全局标识符）。
     * `book_clean_rules.ts` 以裸标识符调用（`booksApi(...)` / `booksShowToast(...)` /
     * `booksEscapeHTML(...)`）→ 需 `function` 声明。
     * ⚠️ 只登记 `function` 形态，**不登记** `Window.X`：本工程 TS 源内无 `window.booksXxx` 访问。
     */
    function booksApi(url: string, options?: any): Promise<any>;
    function booksShowToast(msg: string, type?: string): void;
    function booksEscapeHTML(s: any): string;

    // ---------------- 【资源版本助手注入点】 ----------------
    /** assets.py:14 示例：`window.FOO_V = '{{ asset_v(...) }}'` 的动态键容器。 */
    var ASSET_V: Record<string, string>;

    // ---------------- 【模块化外壳容器】 ----------------
    /** 各 IIFE 文件在灰度期的统一挂载点（可逐步细化）。 */
    var __PCLOUD__: Record<string, any>;

    // ==================================================================
    // 【T4-B 域间共享符号补登记：裸标识符形态】
    // 来源：6 个分池 tsc 实测的 TS2304（Cannot find name）。
    // 形态选择依据「与池内同名声明可合并」：
    //   · 池内已有 `function X` -> 此处 `function X(...args: any[]): any;`
    //     （函数声明间为**重载合并**；同 in-repo 先例 L215-233 的 toast）
    //   · 否则                 -> `var X: any;`
    //     （var 与池内 var/let/const 同名可合并；无声明时引入新全局）
    //   ⚠️ 若对「池内 function」错用 `var`，会触发 TS2300/TS6200。
    // ==================================================================
    // ---- 与池内 function 同名的（重载合并） ----
    function adjustContentMargin(...args: any[]): any;
    function adjustVerticalLayout(...args: any[]): any;
    function bootstrapPlayer(...args: any[]): any;
    function checkFavoriteStatus(...args: any[]): any;
    function escapeHtml(...args: any[]): any;
    /** player_mobile_xg.html 小窗展开按钮的裸调用（`onclick="expandPlayer()"`）。 */
    function expandPlayer(...args: any[]): any;
    function initSubtitleStyleControls(...args: any[]): any;
    function loadLibrary(...args: any[]): any;
    function loadVideoMetadata(...args: any[]): any;
    function refreshSubtitleStatus(...args: any[]): any;
    function resetFsTransform(...args: any[]): any;
    function restoreFromFloating(...args: any[]): any;
    function resumeAfterInterruption(...args: any[]): any;
    function showAlert(...args: any[]): any;

    // ---- 其余（自由全局 / 与池内 var 合并） ----
    var AudioFXEngine: any;
    var FileSelector: any;
    var FloatingPlayer: any;
    var SourceEpisodes: any;
    var WebRTCPlayer: any;
    var XgHelper: any;
    var XgPlayerHelper: any;
    var changeZoom: any;
    var closeAudioMenu: any;
    var closeEditPop: any;
    var closeLibraryQuick: any;
    var closeReplaceModal: any;
    var hideComicMenu: any;
    var io: any;
    var loadArsmBooks: any;
    var loadConcurrency: any;
    var loadHotwords: any;
    var loadPluginStatus: any;
    var loadTaskList: any;
    var loadVivoAccount: any;
    var mergeSelectedParagraphs: any;
    var onEngineChange: any;
    var onSentenceClick: any;
    var proofSave: any;
    var proofT2sSentence: any;
    var proofUndo: any;
    var recordRecentVisit: any;
    var scrollToPage: any;
    var splitAtCursor: any;
    var switchMtxtTab: any;
    var videojs: any;
}

export {};
