/**
 * filter/superres.js - 视频实时超分辨率（Super-Resolution）
 * 路径A（WebGL 感知超分）：在 runtime.js 滤镜链末尾做「放大画布 + 边缘自适应非锐化」，手机/电脑通用。
 * 路径B（WebGPU AI 超分 · 实验）：用 WebGPU 渲染管线对视频做高质量重采样（Lanczos-2），
 *   需浏览器支持 WebGPU。新版 Chrome（含安卓）/ Safari 17.4+（含 iOS）已支持，故不再按移动端 UA 强制置灰，
 *   仅当 navigator.gpu 缺失时才禁用，交由用户实测；移动端对视频帧纹理导入的支持/性能需真机验证。
 * 本文件负责：① 向滤镜面板注入「超分」标签页与开关；② 路径B 的 WebGPU 生命周期管理。
 * 加载方式：由 filter.js 的 MODULES 自动加载（?v=VERSION），无需在各模板单独引脚本。
 */
'use strict';

// ===================== 路径B：WebGPU 超分引擎 =====================
window.SuperResWebGPU = (function () {
    let device = null;
    let context = null;
    let canvas = null;
    let pipeline = null;
    let sampler = null;
    let videoTex = null;
    let rafId = null;
    let scale = 2;
    let videoEl = null;
    let running = false;

    function supported() {
        return !!(navigator.gpu);
    }

    async function ensureDevice() {
        if (device) return true;
        if (!navigator.gpu) return false;
        try {
            // 优先请求高性能 GPU（独显）；Windows 默认常选集显，导致占用高、效果差。
            // 若高性能 adapter 拿不到（如移动端/无独显），回退到默认 adapter。
            let adapter = await navigator.gpu.requestAdapter({ powerPreference: 'high-performance' });
            if (!adapter) adapter = await navigator.gpu.requestAdapter();
            if (!adapter) return false;
            device = await adapter.requestDevice();
            return true;
        } catch (e) {
            console.warn('[SR-B] WebGPU 设备初始化失败:', e);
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
@group(0) @binding(1) var tex: texture_2d<f32>;

fn lanczos(x: f32, a: f32) -> f32 {
  if (x == 0.0) { return 1.0; }
  if (abs(x) >= a) { return 0.0; }
  let px = 3.14159265358979 * x;
  return a * sin(px) * sin(px / a) / (px * px);
}
@fragment
fn fs(in: VSOut) -> @location(0) vec4f {
  let a = 2.0;
  let dims = vec2f(textureDimensions(tex));
  let texel = 1.0 / dims;
  let wx = in.uv.x * dims.x - 0.5;
  let wy = in.uv.y * dims.y - 0.5;
  let ix = floor(wx);
  let iy = floor(wy);
  let fx = wx - ix;
  let fy = wy - iy;
  var col = vec3f(0.0);
  var wsum = 0.0;
  for (var m = -1; m <= 2; m = m + 1) {
    let wyv = lanczos(fy - f32(m), a);
    for (var n = -1; n <= 2; n = n + 1) {
      let wxv = lanczos(fx - f32(n), a);
      let w = wxv * wyv;
      var sx = clamp((ix + f32(n) + 0.5) * texel.x, 0.0, 1.0);
      var sy = clamp((iy + f32(m) + 0.5) * texel.y, 0.0, 1.0);
      let c = textureSample(tex, samp, vec2f(sx, sy)).rgb;
      col += c * w;
      wsum += w;
    }
  }
  col /= max(wsum, 0.0001);
  return vec4f(col, 1.0);
}
`;

    function makeVideoTexture(w, h) {
        if (videoTex) videoTex.destroy();
        videoTex = device.createTexture({
            size: [w, h, 1],
            format: 'rgba8unorm',
            usage: GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST | GPUTextureUsage.RENDER_ATTACHMENT
        });
    }

    async function start(vid) {
        videoEl = vid;
        if (!videoEl) return false;
        if (!await ensureDevice()) return false;

        if (!canvas) {
            canvas = document.createElement('canvas');
            canvas.id = 'webgpu-sr-canvas';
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
        const module = device.createShaderModule({ code: WGSL });
        pipeline = device.createRenderPipeline({
            layout: 'auto',
            vertex: { module: module, entryPoint: 'vs' },
            fragment: { module: module, entryPoint: 'fs', targets: [{ format: fmt }] },
            primitive: { topology: 'triangle-list' }
        });

        // 隐藏原始 <video>（画面由 WebGPU 画布呈现）
        videoEl.style.clipPath = 'inset(100%)';
        running = true;
        loop();
        return true;
    }

    function loop() {
        if (!running) return;
        rafId = requestAnimationFrame(loop);
        if (!videoEl || videoEl.readyState < 2 || !videoEl.videoWidth) return;

        const vw = videoEl.videoWidth;
        const vh = videoEl.videoHeight;
        if (!videoTex || videoTex.width !== vw || videoTex.height !== vh) makeVideoTexture(vw, vh);

        const cw = Math.max(1, Math.floor(vw * scale));
        const ch = Math.max(1, Math.floor(vh * scale));
        if (canvas.width !== cw || canvas.height !== ch) {
            canvas.width = cw;
            canvas.height = ch;
        }

        // CSS 尺寸 = 容器内 contain 适配（与 runtime.js 一致）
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

        try {
            device.queue.copyExternalImageToTexture({ source: videoEl }, { texture: videoTex }, [vw, vh]);
        } catch (e) {
            return;
        }

        const bindGroup = device.createBindGroup({
            layout: pipeline.getBindGroupLayout(0),
            entries: [
                { binding: 0, resource: sampler },
                { binding: 1, resource: videoTex.createView() }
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
        if (videoEl) videoEl.style.clipPath = '';
        if (canvas && canvas.parentNode) canvas.parentNode.removeChild(canvas);
        if (videoTex) { videoTex.destroy(); videoTex = null; }
        context = null;
    }

    return {
        supported: supported,
        start: start,
        stop: stop,
        setScale: function (s) { scale = s; },
        isRunning: function () { return running; }
    };
})();

// ===================== UI 注入 + 开关协调 =====================
window.SuperRes = (function () {
    function inject() {
        // 适配各套滤镜面板结构。
        // 🔴 关键（2026-09-29 修）：注入内容的类名必须**跟随面板自身的类前缀**。
        //   原先一律写死 .filter-row / .filter-val，但 xg 系模板（pc/source/mobile/swipe）
        //   只在自己的 <style> 里定义了 **.xg-filter-row / .xg-filter-val / .mp-… / .sw-…**，
        //   style.css 里的无前缀 .filter-* 根本管不到这些面板
        //   ⇒ 注入的超分 tab 完全没有行距/label 宽度/数值对齐样式，表现为「排版不美观」。
        //   现在按面板实际前缀生成类名。
        //   非 xg #filter-modal          -> .filter-tab / .filter-tab-pane,     前缀 ""
        //   PC xg #filter-panel          -> .xg-filter-tab / .xg-filter-pane,   前缀 "xg-"
        //   手机 xg #filter-menu-modal    -> .mp-filter-tab / .mp-filter-pane,   前缀 "mp-"
        //   刷视频 xg #sw-filter-popover  -> .sw-filter-tab / .sw-filter-pane,   前缀 "sw-"
        // 各面板各自覆盖 switchFilterTab / switchXgFilterTab，故 onclick 统一用 switchFilterTab('sr')
        // 并兼容 xg 的 switchXgFilterTab。
        const containers = document.querySelectorAll('[id="filter-tabs"], .mp-filter-tabs, .sw-filter-tabs');
        containers.forEach(function (container) {
            if (container.dataset.srInjected) return;
            container.dataset.srInjected = '1';

            // 从已有 tab 按钮推断其 class（.filter-tab / .xg-filter-tab / .mp-filter-tab / .sw-filter-tab）
            const sampleBtn = container.querySelector('button');
            const tabClass = sampleBtn ? sampleBtn.className.trim().split(/\s+/)[0] : 'filter-tab';

            // 定位 panel 根，取出一个已有 pane 推断 paneClass / 父容器 / id 前缀
            const root = container.closest('#filter-panel, #filter-modal, #filter-menu-modal, #sw-filter-popover')
                || container.closest('.filter-panel-overlay, .mp-popover, .sw-popover')
                || container.parentElement;
            const samplePane = root ? root.querySelector(
                '.xg-filter-pane, .filter-tab-pane, .mp-filter-pane, .sw-filter-pane'
            ) : null;
            const paneClass = samplePane ? samplePane.className.trim().split(/\s+/)[0] : 'filter-tab-pane';
            const paneParent = samplePane ? samplePane.parentElement : container.parentElement;
            const isSw = paneClass === 'sw-filter-pane' || container.classList.contains('sw-filter-tabs');
            const idPrefix = isSw ? 'sw-tab-' : 'tab-';
            const paneId = idPrefix + 'sr';

            // 🔴 类前缀：与 paneClass 同源，保证注入内容命中该面板自己的样式表
            const pfx = paneClass === 'xg-filter-pane' ? 'xg-'
                : paneClass === 'mp-filter-pane' ? 'mp-'
                    : paneClass === 'sw-filter-pane' ? 'sw-' : '';
            const clsRow = pfx + 'filter-row';
            const clsToggle = pfx + 'filter-toggle-row';
            const clsSubtitle = pfx + 'filter-subtitle';
            const clsVal = pfx + 'filter-val';
            // 切换函数名：xg 面板用 switchXgFilterTab，其余用 switchFilterTab
            const switchFn = (pfx === 'xg-' || pfx === 'sw-' || pfx === 'mp-')
                ? (typeof switchXgFilterTab === 'function' ? 'switchXgFilterTab' : 'switchFilterTab')
                : 'switchFilterTab';

            // 1) 注入「超分」tab 按钮（已存在则跳过——新模板已把超分写成一级 tab）
            if (!container.querySelector('[data-tab="sr"]')) {
                const b = document.createElement('button');
                b.className = tabClass;
                b.dataset.tab = 'sr';
                b.textContent = '超分';
                b.setAttribute('onclick', switchFn + "('sr')");
                container.appendChild(b);
            }

            // 2) 注入超分 pane（新模板已内含 #tab-sr 时跳过，避免重复）
            if (!document.getElementById(paneId) && paneParent) {
                // 若模板已自带 xg 版超分 pane（如 id=tab-sr 且带 sr-hint 结构），不再注入
                if (root && root.querySelector('#tab-sr')) return;

                const pane = document.createElement('div');
                pane.className = paneClass;   // 不带 active -> 默认隐藏
                pane.id = paneId;

                const hasGpu = SuperResWebGPU.supported();
                // 不再按移动端 UA 强制置灰：新版 Chrome（含安卓）/ Safari 17.4+（含 iOS）已支持 WebGPU。
                // 仅当浏览器确实无 navigator.gpu 时禁用，交由用户实测。
                const bDisabled = hasGpu ? '' : 'disabled';
                const bTip = hasGpu ? '' : ' title="当前浏览器不支持 WebGPU"';

                // 精简版：把原本一大段横幅文字压成各项短提示 + 一行脚注
                pane.innerHTML =
                    '<div class="' + clsToggle + '"><label><input type="checkbox" id="f-superRes" onchange="SuperRes.onSuperResChange(this.checked)"><span>超分辨率 (WebGL)</span></label>' +
                        '<span class="sr-hint">边缘锐化，通用</span></div>' +
                    '<div class="' + clsRow + '"><label>放大倍数</label><input type="range" id="f-superResScale" min="1" max="2" step="0.1" value="1.5" oninput="updateFilterSlider(\'superResScale\', this.value)"><span class="' + clsVal + '" id="f-superResScale-val">1.5</span></div>' +
                    '<div class="' + clsRow + '"><label>锐化强度</label><input type="range" id="f-superResStrength" min="0" max="100" step="1" value="50" oninput="updateFilterSlider(\'superResStrength\', this.value)"><span class="' + clsVal + '" id="f-superResStrength-val">50</span></div>' +
                    '<div class="' + clsSubtitle + '">AI 超分（实验）</div>' +
                    '<div class="' + clsToggle + '"><label><input type="checkbox" id="f-aiSuperRes" ' + bDisabled + bTip + ' onchange="SuperRes.onAiSuperResChange(this.checked)"><span>AI超分 (WebGPU)</span></label>' +
                        '<span class="sr-hint">Lanczos-2，画质更好</span></div>' +
                    '<div class="sr-footnote">两条路径互斥；AI 超分需浏览器支持 WebGPU。开启超分需同时启用画面滤镜。</div>';

                paneParent.appendChild(pane);
            }
        });
    }

    function onSuperResChange(on) {
        const s = getFilterSettings();
        s.superRes = on;
        if (on) {
            s.aiSuperRes = false;        // 路径A/B 互斥
            s.enabled = true;            // 超分依赖 WebGL 滤镜链运行
            SuperResWebGPU.stop();
        }
        saveFilterSettings(s);
        const ai = document.getElementById('f-aiSuperRes');
        if (ai) ai.checked = !!s.aiSuperRes;
        const en = document.getElementById('filter-enabled');
        if (en) en.checked = !!s.enabled;
        applyFilter(s);
    }

    function onAiSuperResChange(on) {
        if (on && !SuperResWebGPU.supported()) {
            const el = document.getElementById('f-aiSuperRes');
            if (el) el.checked = false;
            return;
        }
        const s = getFilterSettings();
        s.aiSuperRes = on;
        if (on) {
            s.superRes = false;          // 路径A/B 互斥
            SuperResWebGPU.setScale(Math.min(Math.max(parseFloat(s.superResScale) || 2, 1), 4));
        }
        saveFilterSettings(s);
        const a = document.getElementById('f-superRes');
        if (a) a.checked = !!s.superRes;

        if (on) {
            disableFilter();             // 先停 WebGL 滤镜画布
            const ok = SuperResWebGPU.start(getVideoElement());
            if (!ok) {
                // 移动端 WebGPU 可能不完全支持视频帧纹理导入等，启动失败时优雅回滚
                SuperResWebGPU.stop();
                s.aiSuperRes = false;
                saveFilterSettings(s);
                const ai = document.getElementById('f-aiSuperRes');
                if (ai) ai.checked = false;
                const isMb = /Mobi|Android|iPhone|iPad/i.test(navigator.userAgent) || window.innerWidth < 768;
                if (isMb) {
                    alert('AI 超分启动失败：当前手机浏览器 WebGPU 不支持视频帧处理，已回退到原画面。\n（桌面端 Chrome/Edge 通常可用）');
                } else {
                    alert('AI 超分启动失败：当前浏览器 WebGPU 无法处理视频帧，已回退。');
                }
                if (s.enabled) enableFilter();
                return;
            }
        } else {
            SuperResWebGPU.stop();
            if (s.enabled) enableFilter();
        }
    }

    return {
        supported: function () { return SuperResWebGPU.supported(); },
        inject: inject,
        onSuperResChange: onSuperResChange,
        onAiSuperResChange: onAiSuperResChange
    };
})();

// 初次注入（DOM 就绪即存在时）+ 持续监控：
// 各 xg 模板（手机/刷视频/PC）的滤镜面板为「点开时才渲染」，且各自重写了 toggleFilterMenu、
// 未调用 inject()；用 MutationObserver 在面板任一 tab 容器出现时自动注入，彻底覆盖所有模板，
// 不再依赖某个打开函数是否主动调用 inject。inject() 内部有 srInjected 防重，重复触发安全。
function srEnsureInjected() { window.SuperRes.inject(); }
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', srEnsureInjected);
} else {
    srEnsureInjected();
}
if (!window.__srInjectObserver) {
    let _srThrottle = null;
    window.__srInjectObserver = new MutationObserver(function () {
        if (_srThrottle) return;
        _srThrottle = setTimeout(function () { _srThrottle = null; srEnsureInjected(); }, 150);
    });
    window.__srInjectObserver.observe(document.documentElement, { childList: true, subtree: true });
}
