/* gestures.js - 手势交互（滑动切换/双击/长按/缩放等） */
/* 职责：触摸手势处理，包括 videojs 双指缩放/滑动切换与 xgplayer initSwipeGesture */
/* 来源：从 player_swipe_inline.js 和 player_swipe_xg_inline.js 抽取 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */
/* 说明：videojs 页面在加载时直接注册手势监听；xgplayer 页面由 bootstrap() 调用 initSwipeGesture() */

// ===== videojs 平滑变换动画 =====
function smoothTransform(targetS, targetX, targetY, duration) {
    if (animFrameId) cancelAnimationFrame(animFrameId);
    var startS = videoScale;
    var startX = videoTranslateX;
    var startY = videoTranslateY;
    var startTime = Date.now();

    function animate() {
        var elapsed = Date.now() - startTime;
        var progress = Math.min(1, elapsed / duration);
        var ease = 1 - Math.pow(1 - progress, 3);

        videoScale = startS + (targetS - startS) * ease;
        videoTranslateX = startX + (targetX - startX) * ease;
        videoTranslateY = startY + (targetY - startY) * ease;

        applyVideoTransform();

        if (progress < 1) {
            animFrameId = requestAnimationFrame(animate);
        } else {
            animFrameId = null;
            saveStoredTransform();
        }
    }

    animate();
}

function constrainPosition() {
    var videoEl = getVideoEl();
    if (!videoEl) return;

    var rect = videoEl.getBoundingClientRect();
    var videoW = rect.width;
    var videoH = rect.height;

    var maxTx = (videoW - window.innerWidth) / 2;
    var maxTy = (videoH - window.innerHeight) / 2;

    if (videoScale <= 1.01) {
        videoTranslateX = 0;
        videoTranslateY = 0;
    } else {
        videoTranslateX = clamp(videoTranslateX, -Math.abs(maxTx), Math.abs(maxTx));
        videoTranslateY = clamp(videoTranslateY, -Math.abs(maxTy), Math.abs(maxTy));
    }
}

// ====== videojs 触摸手势处理（仅在 videojs 页面注册）======
if (!document.getElementById('xg-player')) {
    var swipeContainer = document.getElementById('swipe-container');

    swipeContainer.addEventListener('touchstart', function(e) {
        if (animFrameId) {
            cancelAnimationFrame(animFrameId);
            animFrameId = null;
        }

        if (e.touches.length === 1) {
            singleStartY = e.touches[0].clientY;
            singleStartX = e.touches[0].clientX;
            singleEndY = singleStartY;
            singleEndX = singleStartX;
            touchStartTime = Date.now();
            isScrolling = true;
        } else if (e.touches.length === 2) {
            isPinching = true;
            isTransforming = true;
            isScrolling = false;
            pinchStartDist = getDistance(e.touches[0], e.touches[1]);
            pinchStartScale = videoScale;
            pinchStartCenterX = (e.touches[0].clientX + e.touches[1].clientX) / 2;
            pinchStartCenterY = (e.touches[0].clientY + e.touches[1].clientY) / 2;
            pinchStartTx = videoTranslateX;
            pinchStartTy = videoTranslateY;
        }
    }, { passive: false });

    swipeContainer.addEventListener('touchmove', function(e) {
        if (e.touches.length === 1 && !isPinching) {
            singleEndY = e.touches[0].clientY;
            singleEndX = e.touches[0].clientX;
        } else if (e.touches.length === 2 && isPinching) {
            e.preventDefault();
            var curDist = getDistance(e.touches[0], e.touches[1]);
            var curCenterX = (e.touches[0].clientX + e.touches[1].clientX) / 2;
            var curCenterY = (e.touches[0].clientY + e.touches[1].clientY) / 2;

            if (pinchStartDist > 0) {
                var scaleDelta = curDist / pinchStartDist;
                videoScale = pinchStartScale * scaleDelta;
                videoScale = clamp(videoScale, 0.8, 4);
            }

            var dx = curCenterX - pinchStartCenterX;
            var dy = curCenterY - pinchStartCenterY;
            videoTranslateX = pinchStartTx + dx;
            videoTranslateY = pinchStartTy + dy;

            applyVideoTransform();
        }
    }, { passive: false });

    swipeContainer.addEventListener('touchend', function(e) {
        if (isPinching && e.touches.length === 0) {
            isPinching = false;
            isTransforming = false;
            constrainPosition();
            applyVideoTransform();

            if (videoScale < 1) {
                smoothTransform(1.0, 0, 0, 300);
            } else {
                saveStoredTransform();
            }
            return;
        }

        if (isPinching && e.touches.length === 1) {
            isPinching = false;
            isTransforming = false;
            constrainPosition();
            applyVideoTransform();
            saveStoredTransform();
            singleStartY = e.touches[0].clientY;
            singleStartX = e.touches[0].clientX;
            singleEndY = singleStartY;
            singleEndX = singleStartX;
            touchStartTime = Date.now();
            return;
        }

        if (isPinching) return;

        var deltaY = singleStartY - singleEndY;
        var deltaX = singleStartX - singleEndX;
        var elapsed = Date.now() - touchStartTime;

        if (Math.abs(deltaY) > 60 && Math.abs(deltaY) > Math.abs(deltaX) && elapsed < 800) {
            if (deltaY > 0) {
                nextVideo();
            } else {
                prevVideo();
            }
        }
    });

    // 双击重置变换
    swipeContainer.addEventListener('touchend', function(e) {
        if (e.touches.length === 0 && !isPinching) {
            var now = Date.now();
            var delta = now - lastTapTime;
            if (delta < 300 && delta > 0) {
                // 双击 - 重置缩放和位置
                var deltaY = singleStartY - singleEndY;
                var deltaX = singleStartX - singleEndX;
                if (Math.abs(deltaY) < 15 && Math.abs(deltaX) < 15) {
                    resetVideoTransform();
                }
            }
            lastTapTime = now;
        }
    });
}

// ====== xgplayer 手势（initSwipeGesture，由 bootstrap() 调用）======
function initSwipeGesture() {
    const container = document.getElementById('swipe-container');
    if (!container) return;

    // 双指缩放/平移状态
    let pinchStartDist = 0, pinchStartScale = 1;
    let panStartX = 0, panStartY = 0, panStartTx = 0, panStartTy = 0;
    let pinchOriginX = 0, pinchOriginY = 0;
    let isPinching = false;
    let swipeScale = 1, swipeTx = 0, swipeTy = 0;

    container.addEventListener('touchstart', (e) => {
        // 单指触摸时切换控制栏显示/隐藏
        if (e.touches.length === 1) {
            const topBar = document.querySelector('.swipe-top-bar');
            if (topBar && topBar.classList.contains('auto-hidden')) {
                showSwipeControls();
            } else {
                showSwipeControls(); // 重置计时器
            }
        }
        if (e.touches.length === 2) {
            // 进入双指缩放模式
            isPinching = true;
            isDragging = false;
            const t0 = e.touches[0], t1 = e.touches[1];
            pinchStartDist = Math.hypot(t0.clientX - t1.clientX, t0.clientY - t1.clientY);
            pinchStartScale = swipeScale;
            panStartX = (t0.clientX + t1.clientX) / 2;
            panStartY = (t0.clientY + t1.clientY) / 2;
            panStartTx = swipeTx;
            panStartTy = swipeTy;
            pinchOriginX = panStartX;
            pinchOriginY = panStartY;
            e.preventDefault();
            return;
        }
        if (e.touches.length === 1) {
            touchStartY = e.touches[0].clientY;
            touchStartX = e.touches[0].clientX;
            touchStartTime = Date.now();
            isDragging = false;
        }
    }, { passive: false });

    container.addEventListener('touchmove', (e) => {
        if (isPinching && e.touches.length === 2) {
            e.preventDefault();
            const t0 = e.touches[0], t1 = e.touches[1];
            const dist = Math.hypot(t0.clientX - t1.clientX, t0.clientY - t1.clientY);
            if (pinchStartDist <= 0) return;
            const scale = pinchStartScale * (dist / pinchStartDist);
            swipeScale = Math.max(1, Math.min(4, scale));
            const cx = (t0.clientX + t1.clientX) / 2;
            const cy = (t0.clientY + t1.clientY) / 2;
            swipeTx = panStartTx + (cx - panStartX);
            swipeTy = panStartTy + (cy - panStartY);
            applySwipeTransform(pinchOriginX, pinchOriginY);
            return;
        }
        if (e.touches.length !== 1) return;
        const dy = e.touches[0].clientY - touchStartY;
        const dx = e.touches[0].clientX - touchStartX;

        if (Math.abs(dy) > 10 || Math.abs(dx) > 10) {
            isDragging = true;
        }

        if (Math.abs(dy) > Math.abs(dx) && Math.abs(dy) > 50) {
            const page = document.getElementById('swipe-page');
            if (dy < 0) {
                page.style.transform = `translateY(-${Math.min(Math.abs(dy), 100)}px)`;
            } else {
                page.style.transform = `translateY(${Math.min(Math.abs(dy), 100)}px)`;
            }
        }
    }, { passive: false });

    container.addEventListener('touchend', (e) => {
        if (isPinching) {
            // 双指全部离开才结束
            if (e.touches.length < 2) {
                isPinching = false;
            }
            return;
        }
        const dy = e.changedTouches[0].clientY - touchStartY;
        const page = document.getElementById('swipe-page');
        page.style.transform = '';

        if (isDragging && Math.abs(dy) > 80 && Date.now() - touchStartTime < 800) {
            if (dy < 0) {
                nextVideo();
            } else {
                prevVideo();
            }
        }
    });

    function applySwipeTransform(originX, originY) {
        const video = document.querySelector('#xg-player video');
        if (!video) return;
        const rect = video.getBoundingClientRect();
        if (originX === undefined) originX = rect.left + rect.width / 2;
        if (originY === undefined) originY = rect.top + rect.height / 2;
        const localX = originX - rect.left;
        const localY = originY - rect.top;
        const px = (localX / rect.width) * 100;
        const py = (localY / rect.height) * 100;
        video.style.transformOrigin = px + '% ' + py + '%';
        video.style.transform = `translate(${swipeTx}px, ${swipeTy}px) scale(${swipeScale})`;
    }

    // 暴露重置函数给切换视频时调用
    window._resetSwipeTransform = function() {
        swipeScale = 1; swipeTx = 0; swipeTy = 0;
        const video = document.querySelector('#xg-player video');
        if (video) {
            video.style.transform = '';
            video.style.transformOrigin = '';
        }
    };
}
