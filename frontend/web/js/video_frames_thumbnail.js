/* 独立脚本：无海报视频自动生成海报（后端按「40 秒规则」截取单帧）。
 *
 * 作用范围：视频库页（video.html 的 .bilibili-video-card / video_pc.html 的 .video-card）。
 * 逻辑：检测占位图或加载失败的缩略图（含索引里指向已删除海报的死链），调用后端
 * /api/video/frames_thumbnail —— 后端截取第 40 秒的一帧（总时长不足 40 秒则取第 1 秒），
 * 写入海报目录并回写清单索引。**只需成功一次**：之后列表直接返回海报 URL，本脚本不再触发。
 * 成功后回填卡片并写入 sessionStorage，翻页/搜索不重复请求。
 */
(function () {
  'use strict';

  // 判定为"无海报"的占位图特征（src 中包含任一即视为缺失）
  var PLACEHOLDER_MARKS = ['default_video.jpg', 'video-placeholder.png', 'ic_video.svg'];

  var processed = Object.create(null); // 页面级去重（处理中/已成功）
  var queue = [];                      // 待处理任务队列
  var running = 0;
  // 单帧截取（非 40 帧拼接）后单任务很轻，可适度并发把整页卡片填满；后端另有并发去重与
  // 线程池（4 路），这里保持在它之下避免排队堆积。
  var MAX_CONCURRENT = 3;

  function isPlaceholder(src) {
    if (!src) return true;
    for (var i = 0; i < PLACEHOLDER_MARKS.length; i++) {
      if (src.indexOf(PLACEHOLDER_MARKS[i]) !== -1) return true;
    }
    return false;
  }

  // 从卡片提取视频路径：优先 data-path，其次解析播放跳转链接
  function getVideoPath(card) {
    var p = card && card.getAttribute('data-path');
    if (p) {
      try { return decodeURIComponent(p); } catch (e) { return p; }
    }
    var oc = (card && card.getAttribute('onclick')) || '';
    var m = oc.match(/video=([^'"\s]+)/);
    if (m && m[1]) {
      try { return decodeURIComponent(m[1]); } catch (e) { return m[1]; }
    }
    return '';
  }

  function getThumbContainer(card) {
    return card ? card.querySelector('.video-thumb, .bilibili-video-thumb') : null;
  }

  // 扫描网格中所有无海报卡片并入队
  function scan() {
    var grid = document.getElementById('video-grid');
    if (!grid) return;
    var cards = grid.querySelectorAll('.video-card, .bilibili-video-card');
    for (var i = 0; i < cards.length; i++) {
      var card = cards[i];
      var container = getThumbContainer(card);
      if (!container) continue;
      var img = container.querySelector('img');
      var missing = !img || isPlaceholder(img.getAttribute('src') || '') ||
                    (img.complete && img.naturalWidth === 0);
      if (!missing) continue;
      var path = getVideoPath(card);
      if (!path || processed[path]) continue;
      processed[path] = true;
      queue.push({ container: container, path: path });
    }
    pump();
  }

  function pump() {
    while (running < MAX_CONCURRENT && queue.length) {
      var job = queue.shift();
      running++;
      requestThumb(job)
        .catch(function () {})
        .then(function () {
          running--;
          pump();
        });
    }
  }

  function requestThumb(job) {
    var cached = null;
    try { cached = sessionStorage.getItem('vf_thumb:' + job.path); } catch (e) {}
    if (cached) {
      applyThumb(job.container, cached);
      return Promise.resolve();
    }
    return fetch('/api/video/frames_thumbnail', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ video_path: job.path })
    }).then(function (r) { return r.json(); }).then(function (data) {
      if (data && data.success && data.url) {
        try { sessionStorage.setItem('vf_thumb:' + job.path, data.url); } catch (e) {}
        applyThumb(job.container, data.url);
      } else if (data && data.pending) {
        // 后端异步生成中：3s 后轮询，最多 20 次（约 1 分钟），仍失败则放弃该卡片
        var attempt = job._attempt || 0;
        if (attempt < 20) {
          job._attempt = attempt + 1;
          setTimeout(function () { requestThumb(job); }, 3000);
        }
      }
      // data.pending === false 且无 url → 该文件不可解码（后端已记录失败），
      // 保留占位图且不再重试，避免每次进页面都空跑 ffmpeg。
    });
  }

  // 移除占位/图标 img，把联系表缩略图作为背景图插入容器开头（保留徽章等覆盖层）
  function applyThumb(container, url) {
    if (!container) return;
    var urlWithCache = url + (url.indexOf('?') >= 0 ? '&' : '?') + 't=' + Date.now();
    var imgs = container.querySelectorAll('img');
    for (var i = 0; i < imgs.length; i++) {
      if (isPlaceholder(imgs[i].getAttribute('src') || '')) {
        if (imgs[i].parentNode) imgs[i].parentNode.removeChild(imgs[i]);
      }
    }
    var ni = document.createElement('img');
    ni.src = urlWithCache;
    ni.alt = '';
    ni.loading = 'lazy';
    ni.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;object-fit:cover;';
    container.insertBefore(ni, container.firstChild);
  }

  // 监听网格变化（翻页/搜索/视图切换会整体替换 innerHTML）
  function watch() {
    var grid = document.getElementById('video-grid');
    if (!grid) return;
    if (typeof MutationObserver === 'undefined') {
      setTimeout(scan, 800);
      return;
    }
    var timer = null;
    new MutationObserver(function () {
      if (timer) clearTimeout(timer);
      timer = setTimeout(scan, 400);
    }).observe(grid, { childList: true, subtree: true });
    scan();
  }

  function init() {
    if (!document.getElementById('video-grid')) return; // 非视频库页
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', watch);
    } else {
      watch();
    }
  }

  init();
})();
