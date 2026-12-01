/**
 * filter/flowinterp.js - 光流运动补偿插帧（Flow Interpolation，实验）
 * 基于 WebGPU compute shader，实现「块匹配光流估计 + 双向 warp 中间帧」，
 * 相对 interp.js 的帧混合（仅透明渐变）能根据像素真实运动生成中间帧，
 * 快速运动更平滑、重影更少。与 interp.js 互斥，可随时停止回退。
 *
 * 管线（每个视频新帧执行一次）：
 *   ① 灰度化 ② 1/2 下采样 ③ 粗光流（mip 上块匹配，覆盖大运动）
 *   ④ 细光流（全分辨率，以粗流为初值细化） ⑤ 双向 warp 生成中间帧
 *
 * 性能自适应：measureTimeout 统计单帧耗时，若在移动端超时则把光流计算
 * 分辨率降到 1/2（FLOW_SCALE=2），输出仍为全分辨率，保证流畅。
 * 加载方式：由 filter.js 的 MODULES 自动加载（?v=VERSION）。
 */
'use strict';

// ===================== 光流插帧引擎 =====================
window.FlowInterpWebGPU = (function () {
    let device = null;
    let context = null;
    let canvas = null;
    let renderPipeline = null;
    let sampler = null;
    let videoEl = null;
    let prevTex = null;
    let curTex = null;
    let rafId = null;
    let running = false;

    // compute 管线与缓冲
    let csGray = null, csDown = null, csBlock = null;
    let bufGrayA = null, bufGrayB = null, bufMipA = null, bufMipB = null;
    let bufFlowCoarse = null, bufFlow = null;
    let uniGray = null, uniDown = null, uniBlock = null, uniWarp = null;

    let gw = 0, gh = 0;          // 光流计算分辨率（全分辨率=FULL_SCALE=1）
    let FLOW_SCALE = 1;          // 自适应降采样系数（1 或 2）
    const BLOCK = 8;             // 块匹配块尺寸
    const COARSE_RADIUS = 8;     // 粗光流搜索半径（mip 坐标）
    const FINE_RADIUS = 3;       // 细光流细化半径（全分辨率坐标）

    let lastSyncTime = -1;
    // 新帧检测：优先 rVFC 计帧。WebRTC 播放时 video.currentTime 被播放器替换成墙钟
    // 逻辑时间（见 xgplayer_helper.js 劫持），每个 rAF 都在前进 → 整条光流管线会被
    // 按 rAF 频率（60~144Hz）反复跑，而视频只有 30fps → GPU 白烧、主线程争抢。
    let frameSeq = 0;
    let lastSeq = -1;
    let rvfcOn = false;
    let overFlowTimes = 0, sampleCount = 0, accMs = 0;
    let consecFail = 0; // 连续渲染失败计数，用于防黑屏自动回退

    // 启动 rVFC 计帧（幂等）。不支持 rVFC 的浏览器保持 rvfcOn=false，退回 currentTime 判定。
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
            console.warn('[Flow] WebGPU 设备初始化失败:', e);
            return false;
        }
    }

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

    // ---- 着色器 ----
    const VS = `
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
}`;

    const CS_GRAY = `
struct G { w: u32, h: u32, _p0: u32, _p1: u32 };
@group(0) @binding(0) var prev: texture_2d<f32>;
@group(0) @binding(1) var cur: texture_2d<f32>;
@group(0) @binding(2) var<storage, read_write> grayA: array<f32>;
@group(0) @binding(3) var<storage, read_write> grayB: array<f32>;
@group(0) @binding(4) var<uniform> p: G;
@compute @workgroup_size(64)
fn main(@builtin(global_invocation_id) gid: vec3u) {
  let n = p.w * p.h;
  let i = gid.x;
  if (i >= n) { return; }
  let x = i % p.w;
  let y = i / p.w;
  let cA = textureLoad(prev, vec2i(i32(x), i32(y)), 0).rgb;
  let cB = textureLoad(cur, vec2i(i32(x), i32(y)), 0).rgb;
  grayA[i] = dot(cA, vec3f(0.299, 0.587, 0.114));
  grayB[i] = dot(cB, vec3f(0.299, 0.587, 0.114));
}`;

    const CS_DOWN = `
struct G { w: u32, h: u32, _p0: u32, _p1: u32 };
@group(0) @binding(0) var<storage, read> grayA: array<f32>;
@group(0) @binding(1) var<storage, read> grayB: array<f32>;
@group(0) @binding(2) var<storage, read_write> mipA: array<f32>;
@group(0) @binding(3) var<storage, read_write> mipB: array<f32>;
@group(0) @binding(4) var<uniform> p: G;
@compute @workgroup_size(64)
fn main(@builtin(global_invocation_id) gid: vec3u) {
  let mw = (p.w + 1u) / 2u;
  let mh = (p.h + 1u) / 2u;
  let i = gid.x;
  if (i >= mw * mh) { return; }
  let mx = i % mw;
  let my = i / mw;
  var sa = 0.0;
  var sb = 0.0;
  for (var dy = 0u; dy < 2u; dy++) {
    for (var dx = 0u; dx < 2u; dx++) {
      let fx = min(mx * 2u + dx, p.w - 1u);
      let fy = min(my * 2u + dy, p.h - 1u);
      let idx = fy * p.w + fx;
      sa += grayA[idx];
      sb += grayB[idx];
    }
  }
  mipA[i] = sa * 0.25;
  mipB[i] = sb * 0.25;
}`;

    const CS_BLOCK = `
struct F { imgW: u32, imgH: u32, block: u32, radius: i32, useInit: u32, initScale: f32 };
@group(0) @binding(0) var<storage, read> grayA: array<f32>;
@group(0) @binding(1) var<storage, read> grayB: array<f32>;
@group(0) @binding(2) var<storage, read> flowIn: array<f32>;
@group(0) @binding(3) var<storage, read_write> flowOut: array<f32>;
@group(0) @binding(4) var<uniform> p: F;
@compute @workgroup_size(64)
fn main(@builtin(global_invocation_id) gid: vec3u) {
  let gridW = (p.imgW + p.block - 1u) / p.block;
  let gridH = (p.imgH + p.block - 1u) / p.block;
  let i = gid.x;
  if (i >= gridW * gridH) { return; }
  let bx = i % gridW;
  let by = i / gridW;
  let bx0 = i32(bx) * i32(p.block);
  let by0 = i32(by) * i32(p.block);
  var ox = 0;
  var oy = 0;
  if (p.useInit == 1u) {
    let ci = by * gridW + bx;
    ox = i32(flowIn[ci * 2u] * p.initScale);
    oy = i32(flowIn[ci * 2u + 1u] * p.initScale);
  }
  var bestX = ox;
  var bestY = oy;
  var bestSAD = 1e30;
  for (var dy = -p.radius; dy <= p.radius; dy++) {
    for (var dx = -p.radius; dx <= p.radius; dx++) {
      var sad = 0.0;
      for (var py = 0; py < i32(p.block); py++) {
        for (var px = 0; px < i32(p.block); px++) {
          let sx = bx0 + px;
          let sy = by0 + py;
          let tx = sx + ox + dx;
          let ty = sy + oy + dy;
          if (tx < 0 || tx >= i32(p.imgW) || ty < 0 || ty >= i32(p.imgH)) {
            sad += 1e6;
            continue;
          }
          let d = grayA[u32(sy * i32(p.imgW) + sx)] - grayB[u32(ty * i32(p.imgW) + tx)];
          sad += d * d;
        }
      }
      if (sad < bestSAD) {
        bestSAD = sad;
        bestX = ox + dx;
        bestY = oy + dy;
      }
    }
  }
  flowOut[i * 2u] = f32(bestX);
  flowOut[i * 2u + 1u] = f32(bestY);
}`;

    const FS_WARP = `\n${VS}
struct W { flowW: f32, flowH: f32, block: f32, scale: f32, _p0: f32, _p1: f32 };
@group(0) @binding(0) var samp: sampler;
@group(0) @binding(1) var prev: texture_2d<f32>;
@group(0) @binding(2) var cur: texture_2d<f32>;
@group(0) @binding(3) var<storage, read> flow: array<f32>;
@group(0) @binding(4) var<uniform> p: W;
@fragment
fn fs(in: VSOut) -> @location(0) vec4f {
  let dims = vec2f(textureDimensions(prev));
  let px = in.uv.x * dims.x;
  let py = in.uv.y * dims.y;
  let fx = clamp(px / p.scale, 0.0, f32(p.flowW * p.block) - 0.001);
  let fy = clamp(py / p.scale, 0.0, f32(p.flowH * p.block) - 0.001);
  let gi = i32(fy / p.block) * i32(p.flowW) + i32(fx / p.block);
  let mx = flow[gi * 2] * p.scale;
  let my = flow[gi * 2 + 1] * p.scale;
  let uvPrev = vec2f((px - mx * 0.5) / dims.x, (py - my * 0.5) / dims.y);
  let uvCur = vec2f((px + mx * 0.5) / dims.x, (py + my * 0.5) / dims.y);
  let cA = textureSample(prev, samp, uvPrev).rgb;
  let cB = textureSample(cur, samp, uvCur).rgb;
  return vec4f((cA + cB) * 0.5, 1.0);
}`;

    function makeTextures(w, h) {
        const usage = GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST | GPUTextureUsage.COPY_SOURCE | GPUTextureUsage.RENDER_ATTACHMENT;
        if (prevTex && prevTex.width === w && prevTex.height === h && curTex && curTex.width === w && curTex.height === h) return;
        if (prevTex) prevTex.destroy();
        if (curTex) curTex.destroy();
        prevTex = device.createTexture({ size: [w, h, 1], format: 'rgba8unorm', usage: usage });
        curTex = device.createTexture({ size: [w, h, 1], format: 'rgba8unorm', usage: usage });
    }

    // 按计算分辨率(gw,gh)重建 compute 缓冲与管线（FLOW_SCALE 变化时重建）
    function ensureCompute(gwIn, ghIn) {
        if (gw === gwIn && gh === ghIn && bufFlow) return;
        gw = gwIn; gh = ghIn;
        const destroy = function (b) { if (b) b.destroy(); };
        destroy(bufGrayA); destroy(bufGrayB); destroy(bufMipA); destroy(bufMipB);
        destroy(bufFlowCoarse); destroy(bufFlow);
        destroy(uniGray); destroy(uniDown); destroy(uniBlock); destroy(uniWarp);

        const stor = function (size) {
            return device.createBuffer({ size: size * 4, usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST });
        };
        bufGrayA = stor(gw * gh);
        bufGrayB = stor(gw * gh);
        const mw = Math.ceil(gw / 2), mh = Math.ceil(gh / 2);
        bufMipA = stor(mw * mh);
        bufMipB = stor(mw * mh);

        const gridW = Math.ceil(gw / BLOCK), gridH = Math.ceil(gh / BLOCK);
        const gridWm = Math.ceil(mw / BLOCK);
        bufFlow = stor(gridW * gridH * 2);
        bufFlowCoarse = stor(gridWm * gridH * 2);

        const uni5 = function () {
            // uniform 结构体在 uniform 地址空间按 16 字节对齐，6 个标量(24B)实际占 32B
            return device.createBuffer({ size: 32, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST });
        };
        uniGray = uni5(); uniDown = uni5(); uniBlock = uni5(); uniWarp = uni5();

        const module = function (code) { return device.createShaderModule({ code: code }); };
        csGray = device.createComputePipeline({ layout: 'auto', compute: { module: module(CS_GRAY), entryPoint: 'main' } });
        csDown = device.createComputePipeline({ layout: 'auto', compute: { module: module(CS_DOWN), entryPoint: 'main' } });
        csBlock = device.createComputePipeline({ layout: 'auto', compute: { module: module(CS_BLOCK), entryPoint: 'main' } });
        renderPipeline = device.createRenderPipeline({
            layout: 'auto',
            vertex: { module: module(FS_WARP), entryPoint: 'vs' },
            fragment: { module: module(FS_WARP), entryPoint: 'fs', targets: [{ format: navigator.gpu.getPreferredCanvasFormat() }] },
            primitive: { topology: 'triangle-list' }
        });
    }

    function copyToTexture(w, h, target) {
        device.queue.copyExternalImageToTexture({ source: videoEl }, { texture: target }, [w, h]);
    }

    function runCompute(w, h) {
        const gridW = Math.ceil(gw / BLOCK), gridH = Math.ceil(gh / BLOCK);
        const mw = Math.ceil(gw / 2), mh = Math.ceil(gh / 2);
        const gridWm = Math.ceil(mw / BLOCK);

        const enc = device.createCommandEncoder();
        let pass = enc.beginComputePass();
        // ① 灰度化
        pass.setPipeline(csGray);
        pass.setBindGroup(0, device.createBindGroup({
            layout: csGray.getBindGroupLayout(0),
            entries: [
                { binding: 0, resource: prevTex.createView() },
                { binding: 1, resource: curTex.createView() },
                { binding: 2, resource: { buffer: bufGrayA } },
                { binding: 3, resource: { buffer: bufGrayB } },
                { binding: 4, resource: { buffer: uniGray } }
            ]
        }));
        device.queue.writeBuffer(uniGray, 0, new Uint32Array([gw, gh, 0, 0]));
        pass.dispatchWorkgroups(Math.ceil(gw * gh / 64));
        // ② 下采样
        pass.setPipeline(csDown);
        pass.setBindGroup(0, device.createBindGroup({
            layout: csDown.getBindGroupLayout(0),
            entries: [
                { binding: 0, resource: { buffer: bufGrayA } },
                { binding: 1, resource: { buffer: bufGrayB } },
                { binding: 2, resource: { buffer: bufMipA } },
                { binding: 3, resource: { buffer: bufMipB } },
                { binding: 4, resource: { buffer: uniDown } }
            ]
        }));
        device.queue.writeBuffer(uniDown, 0, new Uint32Array([gw, gh, 0, 0]));
        pass.dispatchWorkgroups(Math.ceil(mw * mh / 64));
        // ③ 粗光流（mip，无初值）
        pass.setPipeline(csBlock);
        pass.setBindGroup(0, device.createBindGroup({
            layout: csBlock.getBindGroupLayout(0),
            entries: [
                { binding: 0, resource: { buffer: bufMipA } },
                { binding: 1, resource: { buffer: bufMipB } },
                { binding: 2, resource: { buffer: bufFlowCoarse } },
                { binding: 3, resource: { buffer: bufFlowCoarse } },
                { binding: 4, resource: { buffer: uniBlock } }
            ]
        }));
        device.queue.writeBuffer(uniBlock, 0, new Uint32Array([mw, mh, BLOCK, COARSE_RADIUS, 0, 0]));
        pass.dispatchWorkgroups(Math.ceil(gridWm * gridH / 64));
        // ④ 细光流（全分辨率，以粗流×2为初值）
        pass.setBindGroup(0, device.createBindGroup({
            layout: csBlock.getBindGroupLayout(0),
            entries: [
                { binding: 0, resource: { buffer: bufGrayA } },
                { binding: 1, resource: { buffer: bufGrayB } },
                { binding: 2, resource: { buffer: bufFlowCoarse } },
                { binding: 3, resource: { buffer: bufFlow } },
                { binding: 4, resource: { buffer: uniBlock } }
            ]
        }));
        device.queue.writeBuffer(uniBlock, 0, new Uint32Array([gw, gh, BLOCK, FINE_RADIUS, 1, 0]));
        pass.dispatchWorkgroups(Math.ceil(gridW * gridH / 64));
        pass.end();
        device.queue.submit([enc.finish()]);
    }

    // 调试：将 canvas 纹理回读到 CPU，统计亮度，暴露到 window.__flowLum
    let debugBuf = null;
    let debugMapping = false;
    function readbackLum(w, h) {
        if (debugMapping) return; // 上一次仍在地图阶段，跳过本次
        if (!debugBuf) {
            debugBuf = device.createBuffer({ size: w * h * 4, usage: GPUBufferUsage.COPY_DST | GPUBufferUsage.MAP_READ });
        }
        debugMapping = true;
        const enc = device.createCommandEncoder();
        enc.copyTextureToBuffer({ texture: context.getCurrentTexture() }, { buffer: debugBuf, bytesPerRow: w * 4 }, [w, h]);
        device.queue.submit([enc.finish()]);
        (async function () {
            try {
                await debugBuf.mapAsync(GPUMapMode.READ);
                const d = new Uint8Array(debugBuf.getMappedRange(0, w * h * 4).slice(0));
                let lit = 0, sum = 0, n = w * h;
                for (let i = 0; i < n; i++) {
                    const lum = (d[i * 4] + d[i * 4 + 1] + d[i * 4 + 2]) / 3;
                    sum += lum;
                    if (lum > 10) lit++;
                }
                window.__flowLum = { litPct: Math.round(lit * 100 / n), avgLum: Math.round(sum / n), w: w, h: h };
                debugBuf.unmap();
            } catch (e) { window.__flowLumErr = e.message; }
            debugMapping = false;
        })();
    }

    function renderWarp(w, h) {
        const gridW = Math.ceil(gw / BLOCK), gridH = Math.ceil(gh / BLOCK);
        const enc = device.createCommandEncoder();
        const view = context.getCurrentTexture().createView();
        const pass = enc.beginRenderPass({
            colorAttachments: [{ view: view, clearValue: { r: 0, g: 0, b: 0, a: 1 }, loadOp: 'clear', storeOp: 'store' }]
        });
        pass.setPipeline(renderPipeline);
        pass.setBindGroup(0, device.createBindGroup({
            layout: renderPipeline.getBindGroupLayout(0),
            entries: [
                { binding: 0, resource: sampler },
                { binding: 1, resource: prevTex.createView() },
                { binding: 2, resource: curTex.createView() },
                { binding: 3, resource: { buffer: bufFlow } },
                { binding: 4, resource: { buffer: uniWarp } }
            ]
        }));
        const f = new Float32Array([gridW, gridH, BLOCK, FLOW_SCALE, 0, 0]);
        device.queue.writeBuffer(uniWarp, 0, f);
        pass.draw(3);
        pass.end();
        device.queue.submit([enc.finish()]);
        if (window.__flowDebug === true) readbackLum(w, h);
    }

    async function start(vid) {
        if (!vid) return false;
        videoEl = vid;
        if (!await ensureDevice()) return false;

        if (!canvas) {
            canvas = document.createElement('canvas');
            canvas.id = 'webgpu-flow-canvas';
            canvas.style.cssText = 'position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);pointer-events:none;z-index:2;';
        }
        const container = getContainer();
        if (!container) return false;
        container.style.position = 'relative';
        container.style.zIndex = '1';
        if (!canvas.parentNode) container.appendChild(canvas);

        const w = videoEl.videoWidth || 1280;
        const h = videoEl.videoHeight || 720;
        // 画布尺寸必须在 configure() 之前设置：若在 configure 后再 resize，
        // 部分浏览器会使 getCurrentTexture() 失效，导致渲染失败、画布保持黑色覆盖视频（黑屏）。
        canvas.width = w;
        canvas.height = h;

        const fmt = navigator.gpu.getPreferredCanvasFormat();
        context = canvas.getContext('webgpu');
        context.configure({ device: device, format: fmt, alphaMode: 'opaque' });
        sampler = device.createSampler({ magFilter: 'linear', minFilter: 'linear' });

        makeTextures(w, h);
        try { copyToTexture(w, h, prevTex); copyToTexture(w, h, curTex); } catch (e) { /* 首帧可能无画面 */ }
        ensureCompute(Math.ceil(w / FLOW_SCALE), Math.ceil(h / FLOW_SCALE));

        lastSyncTime = videoEl.currentTime;
        lastSeq = -1;
        startFrameCounter();
        overFlowTimes = 0; sampleCount = 0; accMs = 0;
        consecFail = 0;
        running = true;
        loop();
        return true;
    }

    function loop() {
        if (!running) return;
        rafId = requestAnimationFrame(loop);
        if (!videoEl || videoEl.readyState < 2 || !videoEl.videoWidth) return;

        const vw = videoEl.videoWidth, vh = videoEl.videoHeight;
        makeTextures(vw, vh);

        // 视频尺寸变化时才调整画布并重新 configure（避免每次 resize 后 getCurrentTexture 失效导致黑屏）
        if (canvas.width !== vw || canvas.height !== vh) {
            canvas.width = vw;
            canvas.height = vh;
            context.configure({ device: device, format: navigator.gpu.getPreferredCanvasFormat(), alphaMode: 'opaque' });
        }
        const cont = canvas.parentNode;
        if (cont) {
            const cr = cont.getBoundingClientRect();
            const vRatio = vw / vh, cRatio = cr.width / cr.height;
            let dw, dh;
            if (vRatio > cRatio) { dw = cr.width; dh = dw / vRatio; }
            else { dh = cr.height; dw = dh * vRatio; }
            canvas.style.width = dw + 'px';
            canvas.style.height = dh + 'px';
        }

        const ct = videoEl.currentTime;
        const isNewFrame = rvfcOn ? (frameSeq !== lastSeq) : (ct !== lastSyncTime);
        if (isNewFrame) {
            lastSeq = frameSeq;
            lastSyncTime = ct;
            const t0 = performance.now();
            try {
                copyToTexture(vw, vh, prevTex);
                const tmp = prevTex; prevTex = curTex; curTex = tmp;
                ensureCompute(Math.ceil(vw / FLOW_SCALE), Math.ceil(vh / FLOW_SCALE));
                runCompute(vw, vh);
                renderWarp(vw, vh);
                consecFail = 0;
                window.__flowOK = (window.__flowOK || 0) + 1;
            } catch (e) {
                consecFail++;
                window.__flowERR = e.message;
                console.error('[Flow] 光流管线失败:', e);
                // 连续失败说明本设备无法渲染光流画布，立即停止并移除画布，恢复视频可见，避免黑屏
                if (consecFail >= 10) {
                    window.__flowCrash = e.message;
                    stop();
                    if (window.__onFlowCrash) { try { window.__onFlowCrash(); } catch (_) {} }
                }
                return;
            }
            const dt = performance.now() - t0;
            accMs += dt; sampleCount++;
            if (sampleCount >= 30) {
                const avg = accMs / sampleCount;
                accMs = 0; sampleCount = 0;
                if (avg > 40 && FLOW_SCALE === 1) {
                    FLOW_SCALE = 2; overFlowTimes++;
                    console.warn('[Flow] 单帧耗时偏高，光流计算降为 1/2 分辨率，性能自适应已触发');
                }
            }
        }
    }

    function stop() {
        running = false;
        if (rafId) { cancelAnimationFrame(rafId); rafId = null; }
        if (canvas && canvas.parentNode) canvas.parentNode.removeChild(canvas);
        if (prevTex) { prevTex.destroy(); prevTex = null; }
        if (curTex) { curTex.destroy(); curTex = null; }
        [bufGrayA, bufGrayB, bufMipA, bufMipB, bufFlowCoarse, bufFlow, uniGray, uniDown, uniBlock, uniWarp]
            .forEach(function (b) { if (b) b.destroy(); });
        bufGrayA = bufGrayB = bufMipA = bufMipB = bufFlowCoarse = bufFlow = null;
        uniGray = uniDown = uniBlock = uniWarp = null;
        context = null;
    }

    return {
        supported: supported,
        start: start,
        stop: stop,
        isRunning: function () { return running; },
        getScale: function () { return FLOW_SCALE; }
    };
})();