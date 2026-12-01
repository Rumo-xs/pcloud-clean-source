/* init.js - 初始化逻辑 + 事件绑定 */
/* 职责：根据页面类型（videojs / xgplayer）执行对应的启动引导、事件绑定、定时器 */
/* 来源：从 player_mobile_inline.js 和 player_mobile_xg_inline.js 抽取 */
/* 注意：保留全局作用域；本文件必须在最后加载（base → api → controls → playlist → subtitles → xg → init） */
// 通过容器元素判断当前页面类型
var _isXgPlayerPage = !!document.getElementById('xg-player');
if (_isXgPlayerPage) {
    // ===== xgplayer 页面启动引导（来自 player_mobile_xg_inline.js）=====
    (function initXgPlayer() {
        var params = new URLSearchParams(location.search);
        currentVideoPath = params.get('video') || params.get('path') || '';
        currentVideoName = currentVideoPath.split('/').pop() || '';
        var pnEl = document.getElementById('player-name');
        var vtEl = document.getElementById('video-title');
        if (pnEl)
            pnEl.textContent = currentVideoName || '加载中...';
        if (vtEl)
            vtEl.textContent = currentVideoName || '加载中...';
        if (typeof XgPlayerHelper === 'undefined') {
            document.getElementById('xg-player').innerHTML =
                '<div class="player-error">播放器辅助模块加载失败，请刷新页面</div>';
            return;
        }
        bootstrapPlayer();
        restoreFromFloating();
        refreshSubtitleStatus();
        checkFavoriteStatus();
        // 加载刮削元数据（视频名、简介、主演、标签等）
        loadVideoMetadata();
        // 加载全量视频用于"播完自动接着播下一个"（与 PC 端一致；系列内优先用系列顺序）
        loadAllVideosForEpisodes();
        // 自动连播：PC 端 init 里有，手机端此前漏了 → 播完不自动下一集
        bindAutoPlayEvents();
        // 初始化字幕样式设置（带 localStorage 记忆）
        setTimeout(initSubtitleStyleControls, 500);
        // 滚动收缩为小窗（bilibili 式：往下滑把视频收起来，把面积让给内容）
        window.setupPlayerShrink();
        // 监听全屏变化以重置变换；全屏期间不套用小窗尺寸
        document.addEventListener('fullscreenchange', function () {
            var fs = !!document.fullscreenElement;
            document.body.classList.toggle('mp-fs', fs);
            if (fs) {
                var sec = document.getElementById('player-section');
                if (sec)
                    sec.classList.remove('is-mini');
            }
            else {
                resetFsTransform();
            }
        });
        // 窗口尺寸变化时重新计算布局
        window.addEventListener('resize', function () {
            adjustContentMargin();
            adjustVerticalLayout();
        });
        // 页面卸载前上报最终进度
        window.addEventListener('beforeunload', function () {
            XgPlayerHelper.reportProgress(true);
        });
        // 页面隐藏时上报（移动端切后台）；回到前台时若会话已被销毁则自动续播
        document.addEventListener('visibilitychange', function () {
            if (document.hidden) {
                XgPlayerHelper.snapshotPosition();
                XgPlayerHelper.reportProgress(true);
            }
            else {
                setTimeout(resumeAfterInterruption, 300);
            }
        });
        // iOS 从 bfcache 返回时不会触发 visibilitychange，用 pageshow 兜底
        window.addEventListener('pageshow', function (ev) {
            if (ev && ev.persisted)
                setTimeout(resumeAfterInterruption, 300);
        });
    })();
}
else {
    // ===== videojs 页面启动引导（来自 player_mobile_inline.js）=====
    // 布局调整：加载和 resize 时重算内容区 margin
    window.addEventListener('load', adjustPlayerLayout);
    window.addEventListener('resize', adjustPlayerLayout);
    // 播放器与元数据初始化
    initPlayer();
    loadVideoTags();
    loadVideoGuaxiaoMetadata();
    checkSubtitleStatus();
    loadAllVideosForEpisodes();
    // 页面卸载时保存播放进度和清理转码会话
    window.addEventListener('beforeunload', function () {
        try {
            var p = window._playerInstance;
            if (p && currentVideoPath) {
                var pos = p.currentTime();
                var dur = p.duration() || 0;
                if (pos > 0 && navigator.sendBeacon) {
                    var blob = new Blob([JSON.stringify({
                            video_path: currentVideoPath,
                            video_name: currentVideoName,
                            progress: pos,
                            duration: dur
                        })], { type: 'application/json' });
                    navigator.sendBeacon('/api/video/history/record', blob);
                }
            }
        }
        catch (e) { }
        if (currentToken && navigator.sendBeacon) {
            var blob2 = new Blob([JSON.stringify({ token: currentToken })], { type: 'application/json' });
            navigator.sendBeacon('/api/video/hls_end', blob2);
        }
    });
    // 系列内视频自动连播：每秒检测播放器实例变化并绑定 ended 事件
    setInterval(function () {
        if (window._playerInstance && window._playerInstance !== _lastAutoPlayPlayerInstance) {
            _lastAutoPlayPlayerInstance = window._playerInstance;
            bindAutoPlayEvents();
        }
    }, 1000);
    bindAutoPlayEvents();
}
