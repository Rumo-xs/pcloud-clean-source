(function() {
'use strict';

let player;
let transcodingCheckInterval = null;
let currentQuality = '高清';
let videoPathForSubtitle = '';
let isNativePlayerActive = false;

const NATIVE_SUPPORTED_EXTS = ['.mp4', '.m4v', '.mov', '.webm'];
const NON_NATIVE_EXTS = ['.mkv', '.avi', '.flv', '.wmv', '.ts', '.m2ts', '.mts',
                        '.mpg', '.mpeg', '.3gp', '.f4v', '.rmvb', '.rm', '.vob'];

function isInWebView() {
    const ua = navigator.userAgent || '';
    return (window.SmediaBridge && window.SmediaBridge.playVideo) ||
           ua.includes('SmediaApp') ||
           ua.includes('SmediaWebView');
}

function canNativePlay(ext) {
    if (!isInWebView()) return false;
    const lower = ext.toLowerCase();
    return NATIVE_SUPPORTED_EXTS.includes(lower) || NON_NATIVE_EXTS.includes(lower);
}

function getFileExt(path) {
    const idx = path.lastIndexOf('.');
    return idx >= 0 ? path.substring(idx) : '';
}

async function playWithNativePlayer(videoPath, videoName) {
    isNativePlayerActive = true;
    try {
        let subtitleUrl = '';
        try {
            const subRes = await fetch('/api/video/subtitle/check?video_path=' + encodeURIComponent(videoPath));
            const subData = await subRes.json();
            if (subData.exists && subData.subtitles && subData.subtitles.length > 0) {
                subtitleUrl = subData.subtitles[0].url || '';
            }
        } catch (e) {}

        const title = videoName || videoPath.split('/').pop();

        if (window.PcloudApp && window.PcloudApp.playVideo) {
            window.PcloudApp.playVideo(JSON.stringify({
                videoPath: videoPath,
                title: title,
                subtitleUrl: subtitleUrl
            }));
        } else if (window.SmediaBridge && window.SmediaBridge.playVideo) {
            const videoUrl = '/api/video/raw?path=' + encodeURIComponent(videoPath);
            window.SmediaBridge.playVideo(JSON.stringify({
                url: videoUrl,
                title: title,
                subtitle: subtitleUrl,
                path: videoPath
            }));
        } else {
            const videoUrl = '/api/video/raw?path=' + encodeURIComponent(videoPath);
            window.location.href = 'pycloud://play?url=' + encodeURIComponent(videoUrl) +
                '&title=' + encodeURIComponent(title) +
                '&subtitle=' + encodeURIComponent(subtitleUrl) +
                '&path=' + encodeURIComponent(videoPath);
        }

        showNativePlayerUI(title);
        return true;
    } catch (e) {
        console.error('原生播放器启动失败:', e);
        isNativePlayerActive = false;
        return false;
    }
}

function showNativePlayerUI(title) {
    const container = document.getElementById('video-container');
    if (!container) return;
    container.innerHTML = `
        <div style="display:flex;flex-direction:column;align-items:center;justify-content:center;height:100%;color:#fff;background:#000;">
            <div style="font-size:48px;margin-bottom:16px;"><img src="/icons/ic_video.svg" alt="" style="width:48px;height:48px;"></div>
            <div style="font-size:18px;margin-bottom:8px;">正在调起原生播放器...</div>
            <div style="font-size:14px;color:#99a3ba;margin-bottom:20px;">${title || ''}</div>
            <div style="font-size:13px;color:#6b7a94;">如果没有自动弹出，请点击下方按钮</div>
            <button onclick="retryNativePlayer()" style="margin-top:16px;padding:10px 24px;background:#5b9cf5;color:#fff;border:none;border-radius:8px;cursor:pointer;font-size:14px;">重新打开</button>
        </div>
    `;
}

window.retryNativePlayer = function() {
    if (videoPathForSubtitle) {
        playWithNativePlayer(videoPathForSubtitle);
    }
};

const QUALITY_FOLDER_MAP = {
    '标清': '480p',
    '高清': '720p',
    '原画': 'original'
};

async function initPlayer(videoPath) {
    videoPathForSubtitle = videoPath;
    const ext = getFileExt(videoPath);
    const videoName = videoPath.split('/').pop();

    if (player) {
        player.dispose();
        player = null;
    }

    if (isInWebView() && canNativePlay(ext)) {
        const ok = await playWithNativePlayer(videoPath, videoName);
        if (ok) return;
    }

    try {
        const res = await fetch('/api/video/hls_play', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({video_path: videoPath, caps: (window.ClientCaps ? ClientCaps.get() : null)})
        });
        const data = await res.json();

        if (!data.success) {
            if (data.type === 'unsupported_codec' || data.codec) {
                // 优先用服务端给的精确原因（能力感知决策：可能实测不支持/容器不支持）
                var msg = data.error || ('当前视频编码为 ' + (data.codec || '未知') + '，浏览器无法原生播放，请先转码。');
                msg += '\n是否前往“转码任务”？';
                if (confirm(msg)) {
                    window.location.href = (data.transcode_url || '/settings/video-mgr?tab=transcode-jobs&open_transcode=1') +
                        '&video_path=' + encodeURIComponent(videoPath);
                }
                return;
            }
            alert('无法播放: ' + (data.error || '未知错误'));
            return;
        }

        // HLS 已停用：后端只可能返回 raw，其余类型一律回退 raw 原始文件流
        const rawUrl = data.url || ('/api/video/raw?path=' + encodeURIComponent(videoPath));
        startVideoPlayer(rawUrl, 'video/mp4', null, videoPath);

    } catch (err) {
        alert('播放器加载失败: ' + err.message);
    }
}

// HLS 已停用：switchQuality / showTranscodingUI / buildHlsUrl 不再使用，以下仅作历史保留
// function switchQuality(newQuality) { ... }
// function buildHlsUrl(token, quality) { ... }
// function showTranscodingUI(data, token, videoId, videoPath) { ... }

function startVideoPlayer(src, type, quality, videoPath) {
    const container = document.getElementById('video-container');
    if (!container) return;

    // 重置容器并插入 video 元素
    const videoHtml = `
        <video
            id="my-video"
            class="video-js vjs-big-play-centered vjs-fluid"
            controls
            preload="auto"
            playsinline
            style="width:100%;height:100%;background:#000;"
        >
            <source src="${src}" type="${type}"/>
        </video>
    `;
    container.innerHTML = videoHtml;

    player = videojs('my-video', {
        autoplay: false,
        controls: true,
        responsive: true,
        fluid: true,
        playbackRates: [0.5, 1, 1.25, 1.5, 2],
        html5: {
            nativeTextTracks: true,
            hls: {overrideNative: true}
        },
        controlBar: {
            children: [
                'playToggle',
                'volumePanel',
                'currentTimeDisplay',
                'timeDivider',
                'durationDisplay',
                'progressControl',
                'playbackRateMenuButton',
                'fullscreenToggle'
            ]
        }
    });

    const qIndicator = document.getElementById('current-quality-indicator');
    if (qIndicator) qIndicator.textContent = quality || '播放中';

    if (videoPath) {
        loadAndShowSubtitle(videoPath);
    }
}

function loadAndShowSubtitle(videoPath) {
    fetch(`/api/video/subtitle/check?video_path=${encodeURIComponent(videoPath)}`)
        .then(r => r.json())
        .then(data => {
            if (data.exists && data.subtitles && data.subtitles.length > 0 && player) {
                player.ready(() => {
                    try {
                        // 禁用所有现有字幕
                        const old = player.remoteTextTracks();
                        if (old) {
                            for (let i = old.length - 1; i >= 0; i--) {
                                old[i].mode = 'disabled';
                                player.removeRemoteTextTrack(old[i]);
                            }
                        }
                        // 添加字幕
                        const sub = data.subtitles[0];
                        const track = player.addRemoteTextTrack({
                            kind: 'subtitles',
                            src: sub.url,
                            srclang: 'zh',
                            label: sub.label || '字幕',
                            default: true
                        }, false);
                        // 激活字幕
                        setTimeout(() => {
                            const tracks = player.remoteTextTracks();
                            for (let i = 0; i < tracks.length; i++) {
                                if (tracks[i].label === (sub.label || '字幕')) {
                                    tracks[i].mode = 'showing';
                                    break;
                                }
                            }
                        }, 300);
                    } catch (e) {
                        console.error('字幕加载失败:', e);
                    }
                });
            }
        })
        .catch(() => {});
}

// HLS 已停用：showTranscodingUI（转码等待界面）整体注释，无调用方
// function showTranscodingUI(data, token, videoId, videoPath) {
//     ...（已停用）
// }

window.addEventListener('beforeunload', () => {
    if (transcodingCheckInterval) clearInterval(transcodingCheckInterval);
});

// ===== 播放器快捷键 =====
(function() {
    if (window.shortcutManager) {
        shortcutManager.setContext('player');

        shortcutManager.register('player', 'space', function() {
            if (player && !player.paused()) {
                player.pause();
            } else if (player) {
                player.play();
            }
        }, '暂停/播放');

        shortcutManager.register('player', 'arrowleft', function() {
            if (player) {
                player.currentTime(Math.max(0, player.currentTime() - 10));
            }
        }, '快退10秒');

        shortcutManager.register('player', 'arrowright', function() {
            if (player) {
                player.currentTime(player.currentTime() + 10);
            }
        }, '快进10秒');

        shortcutManager.register('player', 'arrowup', function() {
            if (player) {
                const currentVol = player.volume();
                player.volume(Math.min(1, currentVol + 0.1));
            }
        }, '音量+10%');

        shortcutManager.register('player', 'arrowdown', function() {
            if (player) {
                const currentVol = player.volume();
                player.volume(Math.max(0, currentVol - 0.1));
            }
        }, '音量-10%');

        shortcutManager.register('player', 'f', function() {
            if (player) {
                player.requestFullscreen();
            }
        }, '全屏切换');

        shortcutManager.register('player', 'm', function() {
            if (player) {
                player.muted(!player.muted());
            }
        }, '静音切换');

        for (let i = 1; i <= 9; i++) {
            shortcutManager.register('player', String(i), function(i) {
                return function() {
                    if (player) {
                        const duration = player.duration();
                        if (duration) {
                            player.currentTime(duration * (i / 10));
                        }
                    }
                };
            }(i), `跳转到${i * 10}%`);
        }

        shortcutManager.register('player', 'ctrl+arrowleft', function() {
            if (player) {
                player.currentTime(Math.max(0, player.currentTime() - 5));
            }
        }, '快退5秒');

        shortcutManager.register('player', 'ctrl+arrowright', function() {
            if (player) {
                player.currentTime(player.currentTime() + 5);
            }
        }, '快进5秒');

        shortcutManager.register('player', 'ctrl+arrowup', function() {
            if (player) {
                const currentVol = player.volume();
                player.volume(Math.min(1, currentVol + 0.05));
            }
        }, '音量+5%');

        shortcutManager.register('player', 'ctrl+arrowdown', function() {
            if (player) {
                const currentVol = player.volume();
                player.volume(Math.max(0, currentVol - 0.05));
            }
        }, '音量-5%');
    }
})();

})();
