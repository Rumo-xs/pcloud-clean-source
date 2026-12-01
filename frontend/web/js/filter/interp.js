/**
 * filter/interp.js - 视频帧混合插帧（Frame Interpolation，实验）
 * 基于 WebGPU 渲染管线，在每对相邻原始帧之间按可调倍率(1.5x~3x)输出中间混合帧，
 * 使画面在帧间平滑过渡，视觉上降低帧跳变感。复用 superres.js 的 WebGPU 基础设施。
 * 原理：requestAnimationFrame 渲染循环 + requestVideoFrameCallback 检测视频帧到达，
 *       维护"上一帧/当前帧"两张纹理，用 uniform 混合权重按倍率阶梯量化输出。
 * 加载方式：由 filter.js 的 MODULES 自动加载（?v=VERSION），无需在各模板单独引脚本。
 * 注意：本功能为实验性帧混合，非光流运动补偿；快速运动可能有轻微重影。
 */
'use strict';

// ===================== 插帧引擎 =====================
window.FrameInterpWebGPU = (function () {
    let device = null;
    let context = null;
    let canvas = null;
    let pipeline = null;
    let sampler = null;
    let uniform = null;
    let prevTex = null;
    let curTex = null;
    let rafId = null;
    let videoEl = null;
    let running = false;
    let rate = 2.0;              // 插帧倍率 1.5 ~ 3
    let lastSyncTime = -1;       // 最近一次同步纹理时的 video.currentTime
    let lastMediaTime = -1;
    let frameInterval = 1 / 30;  // 视频帧间隔（秒），由**帧到达的墙钟间隔**测量
    let lastArrival = 0;         // 最近一次视频帧到达的 performance.now()
    // 新帧检测：优先 requestVideoFrameCallback 计帧。**不能只用 video.currentTime 变化**：
    // WebRTC 播放时播放器把 video.currentTime 替换成墙钟逻辑时间（见 xgplayer_helper.js
    // 的 currentTime 劫持），它每个 rAF 都在前进 → 每帧都被误判成"新帧"，
    // 结果 ①补帧权重按 rAF 间隔(~16ms)算错 ②每帧都上传整帧纹理（GPU 空转、掉帧）。
    let frameSeq = 0;            // rVFC 计帧（真实新帧数）
    let lastSeq = -1;
    let rvfcOn = false;          // 是否启用 rVFC 检测（不支持则退回 currentTime 判定）
    let lastFrameWall = 0;       // 上一帧到达的 performance.now()（测帧间隔用）

    function supported() {
        return !!(navigator.gpu);
    }

    async function ensureDevice() {
        if (device) return true;
        if (!navigator.gpu) return false;
        try {
            let adapter = await navigator.gpu.requestAdapter({ powerPreference: 'high-performance' });
            if (!adapter) adapter = await navigator.gpu.requestAdapter();
            if (!adapter) return false;
            device = await adapter.requestDevice();
            return true;
        } catch (e) {
            console.warn('[Interp] WebGPU 设备初始化失败:', e);
            return false;
        }
    }

    // 复用 superres 的容器探测逻辑
    function getContainer() {
        const playerEl = document.querySelector('.video-js');
        let c = playerEl || document.getElementById('video-container');
        if (!c) {
            const x = document.getElementById('xg-player');
            if (x) c = x.querySelector('.xgplayer') || x;
        }
        if (!c) {
            const f = document.getElementById('floating-player');
            if (f) c = f.querySelector('.fp-video-wrap') || f;
        }
        return c;
    }

    const WGSL = `
struct VSOut {
  @builtin(position) pos: vec4f,
  @location(0) uv: vec2f,
};
@vertex
fn vs(@builtin(vertex_index) vi: u32) -> VSOut {
  var p = array<vec2f,3>(vec2f(-1.0,-1.0), vec2f(3.0,-1.0), vec2f(-1.0,3.0));
  var out: VSOut;
  out.pos = vec4f(p[vi], 0.0, 1.0);
  var uv = p[vi] * 0.5 + vec2f(0.5);
  out.uv = vec2f(uv.x, 1.0 - uv.y);
  return out;
}
@group(0) @binding(0) var samp: sampler;
@group(0) @binding(1) var texPrev: texture_2d<f32>;
@group(0) @binding(2) var texCur:  texture_2d<f32>;
struct MixParams { weight: f32, };
@group(0) @binding(3) var<uniform> params: MixParams;
@fragment
fn fs(in: VSOut) -> @location(0) vec4f {
  let p = textureSample(texPrev, samp, in.uv).rgb;
  let c = textureSample(texCur, samp, in.uv).rgb;
  let col = mix(p, c, clamp(params.weight, 0.0, 1.0));
  return vec4f(col, 1.0);
}
`;

    function makeTextures(w, h) {
        // 从 <canvas> 元素拷贝到纹理时，目标需同时具备 COPY_DST 与 RENDER_ATTACHMENT
        const usage = GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST | GPUTextureUsage.COPY_SOURCE | GPUTextureUsage.RENDER_ATTACHMENT;
        if (prevTex && prevTex.width === w && prevTex.height === h && curTex && curTex.width === w && curTex.height === h) return;
        if (prevTex) prevTex.destroy();
        if (curTex) curTex.destroy();
        prevTex = device.createTexture({ size: [w, h, 1], format: 'rgba8unorm', usage: usage });
        curTex = device.createTexture({ size: [w, h, 1], format: 'rgba8unorm', usage: usage });
    }

    // 测量帧间隔：用**帧到达的墙钟间隔**（秒）。
    // 旧实现用 video.currentTime 差值 —— WebRTC 下该值是墙钟逻辑时间，每个 rAF 都在前进，
    // 算出来恒为 ~16ms（rAF 周期）而非真实帧间隔，导致混合权重错倍、补帧看起来"忽快忽慢"。
    function measureInterval() {
        const now = performance.now();
        if (lastFrameWall > 0) {
            const dt = (now - lastFrameWall) / 1000;
            if (dt > 0.001 && dt < 0.5) frameInterval = dt;  // 忽略异常值（暂停/卡顿/追帧）
        }
        lastFrameWall = now;
        lastArrival = now;
    }

    // 启动 rVFC 计帧（幂等）。不支持的浏览器保持 rvfcOn=false，退回 currentTime 判定。
    function startFrameCounter() {
        if (!videoEl || !videoEl.requestVideoFrameCallback) return;
        rvfcOn = true;
        (function tick() {
            if (!running || !videoEl || !videoEl.requestVideoFrameCallback) return;
            videoEl.requestVideoFrameCallback(function () {
                frameSeq++;
                tick();
            });
        })();
    }

    // 视频帧 → GPU 纹理：直接从 <video> 拷贝（与 superres.js 相同的已验证路径）。
    // 不要经 2D 中转 canvas —— copyExternalImageToTexture 从 canvas 读取时，
    // 在部分浏览器上读不到最近的 drawImage 结果，导致纹理定格在旧帧、画面卡住。
    function copyVideoToTexture(w, h, target) {
        device.queue.copyExternalImageToTexture({ source: videoEl }, { texture: target || curTex }, [w, h]);
    }

    async function start(vid) {
        if (!vid) return false;
        videoEl = vid;
        if (!await ensureDevice()) return false;

        if (!canvas) {
            canvas = document.createElement('canvas');
            canvas.id = 'webgpu-interp-canvas';
            canvas.style.cssText = 'position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);pointer-events:none;z-index:2;';
        }
        const container = getContainer();
        if (!container) return false;
        container.style.position = 'relative';
        container.style.zIndex = '1';
        if (!canvas.parentNode) container.appendChild(canvas);

        const fmt = navigator.gpu.getPreferredCanvasFormat();
        context = canvas.getContext('webgpu');
        context.configure({ device: device, format: fmt, alphaMode: 'opaque' });
        sampler = device.createSampler({ magFilter: 'linear', minFilter: 'linear' });
        uniform = device.createBuffer({ size: 16, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST });
        const module = device.createShaderModule({ code: WGSL });
        pipeline = device.createRenderPipeline({
            layout: 'auto',
            vertex: { module: module, entryPoint: 'vs' },
            fragment: { module: module, entryPoint: 'fs', targets: [{ format: fmt }] },
            primitive: { topology: 'triangle-list' }
        });

        // 初始帧同步到 prev/cur，避免首帧混合空白
        const w = videoEl.videoWidth || 1280;
        const h = videoEl.videoHeight || 720;
        makeTextures(w, h);
        try {
            copyVideoToTexture(w, h, prevTex);
            copyVideoToTexture(w, h, curTex);
        } catch (e) { /* 首帧可能无画面，忽略 */ }

        lastSyncTime = videoEl.currentTime;
        lastMediaTime = -1;
        lastArrival = performance.now();
        lastSeq = -1;
        lastFrameWall = 0;

        // 不再用 clipPath 隐藏视频元素：clip 后 drawImage 取不到新帧会定格。
        // 本 canvas 为 opaque 且 z-index:2，自然覆盖下方视频画面。
        running = true;
        startFrameCounter();   // 真实新帧计数（见变量区注释）
        loop();
        return true;
    }

    function loop() {
        if (!running) return;
        rafId = requestAnimationFrame(loop);
        if (!videoEl || videoEl.readyState < 2 || !videoEl.videoWidth) return;

        const vw = videoEl.videoWidth;
        const vh = videoEl.videoHeight;
        makeTextures(vw, vh);

        const cw = Math.max(1, vw);
        const ch = Math.max(1, vh);
        if (canvas.width !== cw || canvas.height !== ch) { canvas.width = cw; canvas.height = ch; }

        // CSS 尺寸 = 容器内 contain 适配
        const cont = canvas.parentNode;
        if (cont) {
            const cr = cont.getBoundingClientRect();
            const vRatio = vw / vh;
            const cRatio = cr.width / cr.height;
            let dw, dh;
            if (vRatio > cRatio) { dw = cr.width; dh = dw / vRatio; }
            else { dh = cr.height; dw = dh * vRatio; }
            canvas.style.width = dw + 'px';
            canvas.style.height = dh + 'px';
        }

        // 视频帧更新检测：优先 rVFC 计帧（真实新帧）；不支持时才用 currentTime 变化
        const ct = videoEl.currentTime;
        const isNewFrame = rvfcOn ? (frameSeq !== lastSeq) : (ct !== lastSyncTime);
        if (isNewFrame) {
            lastSeq = frameSeq;
            lastSyncTime = ct;
            measureInterval();
            try {
                // 新帧写入 prevTex 缓冲；交换后 curTex 持最新帧、prevTex 持上一帧。
                // 混合方向由旧帧→新帧（见下方 mix(prev,cur,weight)），画面平滑前进。
                copyVideoToTexture(vw, vh, prevTex);
                window.__interpOK = (window.__interpOK || 0) + 1;
            } catch (e) {
                window.__interpERR = e.message;
                console.error('[Interp] 纹理更新失败:', e);
                return;
            }
            // 交换 prev/cur 引用：避免依赖 device.queue.copyTextureToTexture（部分 WebGPU 实现不可用）。
            const t = prevTex; prevTex = curTex; curTex = t;
            lastArrival = performance.now();
        }
        if (window.__interpDebug && performance.now() - window.__interpDebug > 1000) {
            window.__interpDebug = performance.now();
            console.log('[Interp] RAF ct=' + videoEl.currentTime + ' running=' + running);
        }

        // 按倍率阶梯量化混合权重（区间中点）
        const progress = Math.min((performance.now() - lastArrival) / 1000 / frameInterval, 1);
        const k = Math.min(Math.floor(progress * rate), Math.max(1, Math.floor(rate)) - 1);
        const weight = (k + 0.5) / rate;
        device.queue.writeBuffer(uniform, 0, new Float32Array([weight, 0, 0, 0]));

        const bindGroup = device.createBindGroup({
            layout: pipeline.getBindGroupLayout(0),
            entries: [
                { binding: 0, resource: sampler },
                { binding: 1, resource: prevTex.createView() },
                { binding: 2, resource: curTex.createView() },
                { binding: 3, resource: { buffer: uniform } }
            ]
        });

        const encoder = device.createCommandEncoder();
        const view = context.getCurrentTexture().createView();
        const pass = encoder.beginRenderPass({
            colorAttachments: [{ view: view, clearValue: { r: 0, g: 0, b: 0, a: 1 }, loadOp: 'clear', storeOp: 'store' }]
        });
        pass.setPipeline(pipeline);
        pass.setBindGroup(0, bindGroup);
        pass.draw(3);
        pass.end();
        device.queue.submit([encoder.finish()]);
    }

    function stop() {
        running = false;
        if (rafId) { cancelAnimationFrame(rafId); rafId = null; }
        if (canvas && canvas.parentNode) canvas.parentNode.removeChild(canvas);
        if (prevTex) { prevTex.destroy(); prevTex = null; }
        if (curTex) { curTex.destroy(); curTex = null; }
        if (uniform) { uniform.destroy(); uniform = null; }
        context = null;
    }

    return {
        supported: supported,
        start: start,
        stop: stop,
        setRate: function (r) { rate = Math.min(Math.max(r || 2, 1), 4); },
        getRate: function () { return rate; },
        isRunning: function () { return running; }
    };
})();

// ===================== UI 注入：控制栏按钮 + 调节面板 =====================
window.FrameInterp = (function () {
    let panel = null;

    function supportHint() {
        return FrameInterpWebGPU.supported()
            ? ''
            : '（当前浏览器不支持 WebGPU）';
    }

    // 创建通用浮层面板（PC 侧边工具栏 / 手机工具条共用）
    function openPanel(btn) {
        if (panel) closePanel();
        const gpuOk = FrameInterpWebGPU.supported();
        const running = FrameInterpWebGPU.isRunning();
        const curRate = FrameInterpWebGPU.getRate();

        panel = document.createElement('div');
        panel.style.cssText =
            'position:fixed;z-index:30000;background:rgba(22,27,40,0.95);border:1px solid var(--border,#2a2f3d);' +
            'border-radius:12px;padding:14px;width:240px;backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);' +
            'box-shadow:0 12px 40px rgba(0,0,0,0.5);color:var(--text,#eef2f8);font-size:13px;';
        panel.innerHTML =
            '<div style="font-weight:600;margin-bottom:12px;display:flex;justify-content:space-between;align-items:center;">' +
            '  <span>视频插帧（实验）</span>' +
            '  <button onclick="FrameInterp.closePanel()" style="background:none;border:none;color:var(--text2,#9aa);font-size:16px;cursor:pointer;line-height:1;">×</button>' +
            '</div>' +
            '<label style="display:flex;align-items:center;gap:8px;margin-bottom:12px;cursor:pointer;">' +
            '  <input type="checkbox" id="f-interp-on" ' + (gpuOk ? '' : 'disabled') + ' onchange="FrameInterp.toggle(this.checked)" style="width:16px;height:16px;">' +
            '  <span>启用插帧</span>' +
            '</label>' +
            '<div style="margin-bottom:6px;">' +
            '  <label style="display:flex;justify-content:space-between;font-size:12px;color:var(--text2,#9aa);">' +
            '    <span>插帧倍率</span><span id="f-interp-rate-val">' + curRate.toFixed(2) + 'x</span>' +
            '  </label>' +
            '  <input type="range" id="f-interp-rate" min="1.5" max="3" step="0.25" value="' + curRate + '" oninput="FrameInterp.setRate(this.value)">' +
            '</div>' +
            '<label title="基于光流的运动补偿插帧：按像素真实运动生成中间帧，运动更平滑、重影更少，但性能开销大" style="display:flex;align-items:center;gap:8px;margin-bottom:12px;cursor:pointer;">' +
            '  <input type="checkbox" id="f-interp-flow" ' + (gpuOk ? '' : 'disabled') + ' onchange="FrameInterp.toggleFlow(this.checked)" style="width:16px;height:16px;">' +
            '  <span>光流补偿</span>' +
            '</label>' +
            '<div id="f-interp-status" style="font-size:11px;color:var(--text3,#889);line-height:1.5;">' +
            (gpuOk ? (running ? '运行中' : '未运行') : '当前浏览器不支持 WebGPU，插帧不可用') + supportHint() +
            '</div>';

        // 定位在按钮附近
        const r = btn.getBoundingClientRect();
        const pw = 240;
        let left = r.right - pw;
        if (left < 8) left = 8;
        let top = r.bottom + 8;
        if (top + 220 > window.innerHeight) top = r.top - 220;
        panel.style.left = left + 'px';
        panel.style.top = top + 'px';
        document.body.appendChild(panel);

        const on = document.getElementById('f-interp-on');
        if (on) on.checked = running;
        const flow = document.getElementById('f-interp-flow');
        if (flow) flow.checked = FlowInterpWebGPU.isRunning();
    }

    function closePanel() {
        if (panel && panel.parentNode) panel.parentNode.removeChild(panel);
        panel = null;
    }

    function updateStatus() {
        const st = document.getElementById('f-interp-status');
        if (st) {
            const flow = FlowInterpWebGPU.isRunning();
            const blend = FrameInterpWebGPU.isRunning();
            st.textContent = FrameInterpWebGPU.supported()
                ? (flow ? '光流补偿运行中' : (blend ? '帧混合运行中' : '未运行'))
                : '当前浏览器不支持 WebGPU，插帧不可用';
        }
    }

    function toggle(on) {
        if (on) {
            // 与 WebGPU 超分、光流补偿互斥
            FlowInterpWebGPU.stop();
            if (window.SuperResWebGPU && window.SuperResWebGPU.isRunning()) window.SuperResWebGPU.stop();
            const fc = document.getElementById('f-interp-flow');
            if (fc) fc.checked = false;
            const ok = FrameInterpWebGPU.start(getVideoElement());
            if (!ok) {
                FrameInterpWebGPU.stop();
                const cb = document.getElementById('f-interp-on');
                if (cb) cb.checked = false;
                alert('插帧启动失败：当前浏览器 WebGPU 无法处理视频帧。');
            }
        } else {
            FrameInterpWebGPU.stop();
            FlowInterpWebGPU.stop();
        }
        updateStatus();
    }

    // 光流补偿开关：与帧混合互斥，可随时切回
    function toggleFlow(on) {
        if (on) {
            FlowInterpWebGPU.stop();
            if (window.SuperResWebGPU && window.SuperResWebGPU.isRunning()) window.SuperResWebGPU.stop();
            const cb = document.getElementById('f-interp-on');
            if (cb) cb.checked = true;
            // 光流渲染连续失败(设备不兼容)时自动回退到帧混合并复位复选框，避免黑屏
            window.__onFlowCrash = function () {
                const fc = document.getElementById('f-interp-flow');
                if (fc) fc.checked = false;
                if (document.getElementById('f-interp-on') && document.getElementById('f-interp-on').checked) {
                    FrameInterpWebGPU.start(getVideoElement());
                }
                updateStatus();
            };
            const ok = FlowInterpWebGPU.start(getVideoElement());
            if (!ok) {
                window.__onFlowCrash = null;
                FlowInterpWebGPU.stop();
                const fc = document.getElementById('f-interp-flow');
                if (fc) fc.checked = false;
                alert('光流补偿启动失败，已回退到帧混合。');
                if (document.getElementById('f-interp-on') && document.getElementById('f-interp-on').checked) {
                    FrameInterpWebGPU.start(getVideoElement());
                }
            }
        } else {
            window.__onFlowCrash = null;
            FlowInterpWebGPU.stop();
            // 回退到帧混合
            if (document.getElementById('f-interp-on') && document.getElementById('f-interp-on').checked) {
                FrameInterpWebGPU.start(getVideoElement());
            }
        }
        updateStatus();
    }

    function setRate(v) {
        FrameInterpWebGPU.setRate(parseFloat(v));
        const val = document.getElementById('f-interp-rate-val');
        if (val) val.textContent = FrameInterpWebGPU.getRate().toFixed(2) + 'x';
    }

    // 向控制栏注入"插帧"按钮（PC 侧边栏 / 手机工具条）
    function injectToolbar() {
        const pcBar = document.querySelector('.xg-side-toolbar');
        if (pcBar && !pcBar.querySelector('[data-tool="interp"]')) {
            const b = document.createElement('button');
            b.className = 'xg-side-tool-btn';
            b.dataset.tool = 'interp';
            b.title = '插帧';
            b.innerHTML =
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                '<rect x="3" y="4" width="4" height="5" rx="1"/><rect x="17" y="4" width="4" height="5" rx="1"/>' +
                '<rect x="3" y="15" width="4" height="5" rx="1"/><rect x="17" y="15" width="4" height="5" rx="1"/>' +
                '<path d="M7 6.5h10M7 17.5h10"/></svg>' +
                '<span class="tool-tip">插帧</span>';
            b.addEventListener('click', function () { FrameInterp.openPanel(b); });
            pcBar.appendChild(b);
        }

        const mbBar = document.querySelector('.mp-toolbar');
        if (mbBar && !mbBar.querySelector('[data-tool="interp"]')) {
            const b = document.createElement('button');
            b.className = 'mp-tool-btn';
            b.dataset.tool = 'interp';
            b.title = '插帧';
            b.innerHTML =
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                '<rect x="3" y="4" width="4" height="5" rx="1"/><rect x="17" y="4" width="4" height="5" rx="1"/>' +
                '<rect x="3" y="15" width="4" height="5" rx="1"/><rect x="17" y="15" width="4" height="5" rx="1"/>' +
                '<path d="M7 6.5h10M7 17.5h10"/></svg>' +
                '<span>插帧</span>';
            b.addEventListener('click', function () { FrameInterp.openPanel(b); });
            mbBar.appendChild(b);
        }
    }

    function ensure() {
        injectToolbar();
    }

    return {
        inject: ensure,
        openPanel: openPanel,
        closePanel: closePanel,
        toggle: toggle,
        toggleFlow: toggleFlow,
        setRate: setRate
    };
})();

// 初次注入 + 持续监控（侧边工具栏/工具条为页面渲染时出现）
function fInterpEnsureInjected() { window.FrameInterp.inject(); }
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', fInterpEnsureInjected);
} else {
    fInterpEnsureInjected();
}
if (!window.__interpInjectObserver) {
    let _thr = null;
    window.__interpInjectObserver = new MutationObserver(function () {
        if (_thr) return;
        _thr = setTimeout(function () { _thr = null; fInterpEnsureInjected(); }, 300);
    });
    window.__interpInjectObserver.observe(document.documentElement, { childList: true, subtree: true });
}