/* 主阅读器（/reader）交互与进度控制。
   由 reader.html 载入，负责章节加载/渲染、进度持久化、主题与排版设置、
   翻页模式、拖拽进度条、目录、加入书架、全屏阅读与快捷键注册。
   经 window.__readerState / window.__readerGo 与 reader_tts.js 桥接章节状态。 */
const urlParams = new URLSearchParams(window.location.search);
const bookPath = urlParams.get('book');
if (!bookPath)
    location.href = '/books';
// ===== 听书桥（vivo_tts 插件）=====
// 顶层 let 不进 window（经典脚本词法隔离）；把阅读器状态挂到 window 供 reader_tts.js 使用。
window.__readerState = {
    get book() { return bookPath; },
    get nav() { return navData; },
    get index() { return currentIndex; },
    get chapterEl() {
        // 当前章的 .reader-chapter（滚动模式可能多章并存）
        var els = contentEl.querySelectorAll('.reader-chapter');
        for (var i = els.length - 1; i >= 0; i--) {
            if (Number(els[i].dataset.index) === currentIndex)
                return els[i];
        }
        return els[els.length - 1] || contentEl;
    },
    get paginated() { return flowPaginated; },
};
window.__readerGo = function (index, goLast) { jumpToChapter(index, !!goLast); };
document.getElementById('back-btn').onclick = () => {
    if (document.referrer && document.referrer.indexOf('/login') === -1)
        history.back();
    else
        location.href = '/books';
};
document.getElementById('reader-title').innerText = decodeURIComponent(bookPath.split('/').pop());
const storageKey = 'reading_progress_' + bookPath;
const settingsKey = 'reader_settings';
const contentEl = document.getElementById('reader-content');
const progressInd = document.getElementById('progress-indicator');
const tocList = document.getElementById('toc-list');
// @ts-ignore 本模块顶层 `const toolbar` 与宿主环境内建的全局 `toolbar` 同名，
// 运行期 `const` 词法绑定遮蔽之，行为不变；此处仅放行该同名遮蔽。
const toolbar = document.getElementById('reader-toolbar');
const controls = document.getElementById('reader-controls');
const tocEl = document.getElementById('reader-toc');
let navData = [];
let currentIndex = 0;
let flowPaginated = false;
let currentTheme = 'white';
// @ts-ignore 本模块顶层 `let currentPage` 与漫画阅读器导出的同名全局变量，
// 在宿主环境的脚本全局作用域内同名；两者分属不同脚本，运行期互不干扰。
let currentPage = 0;
let totalPages = 0;
let isLoadingNext = false;
let currentChapterContent = '';
let currentEncoding = ''; // 阅读器「文本编码」切换：'' = 自动检测
// ---- 按字符占比的全局进度 ----
let chapterLengths = {}; // {chapterIndex: charCount} 来自 X-Chapter-Length 响应头
let totalLength = 0; // 全书总长度（来自容器 totalLength）
let charStartByIndex = {}; // {chapterIndex: cumulativeStartOffset}
let pendingSeek = null; // {pct, withinFrac, targetIndex} 待渲染后应用
// 拼接章节接口地址，带编码参数（仅当用户手动指定时附加）
function chapterUrl(index) {
    let url = `/api/books/chapter/${encodeURIComponent(bookPath)}/${index}`;
    if (currentEncoding)
        url += `?encoding=${encodeURIComponent(currentEncoding)}`;
    return url;
}
// ---- 阅读进度持久化：localStorage（即时）+ 服务端 SQL（跨设备继承）----
let csrfToken = '';
fetch('/api/auth/csrf_token').then(r => r.json()).then(d => { csrfToken = d.csrf_token || ''; }).catch(() => { });
function persistProgress(index) {
    try {
        localStorage.setItem(storageKey, index);
    }
    catch (e) { }
    if (!csrfToken)
        return;
    let pct = 0;
    if (totalLength > 0) {
        const start = charStartByIndex[index] || 0;
        pct = Math.max(0, Math.min(100, (start / totalLength) * 100));
    }
    fetch('/api/books/progress', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
        body: JSON.stringify({
            path: bookPath,
            chapter: index,
            position: 0,
            percent: Math.round(pct * 10) / 10,
            total_chapters: navData.length,
            title: decodeURIComponent(bookPath.split('/').pop())
        })
    }).catch(() => { });
}
const defaultSettings = {
    theme: 'white',
    customBgColor: '#ffffff',
    customTextColor: '#333333',
    fontFamily: 'Microsoft YaHei,PingFang SC,sans-serif',
    mode: 'scrolled',
    fontSize: 18,
    lineHeight: 1.8,
    paraSpacing: 24,
    paraIndent: true,
    paddingH: 32
};
const presetThemes = {
    white: { bg: '#ffffff', text: '#333333' },
    eyecare: { bg: '#cce8cf', text: '#2d5a30' },
    parchment: { bg: '#f4ecd8', text: '#5c4033' },
    dark: { bg: '#1a1a1a', text: '#e0e0e0' }
};
function loadSettings() {
    const saved = localStorage.getItem(settingsKey);
    let settings = defaultSettings;
    if (saved) {
        try {
            settings = { ...defaultSettings, ...JSON.parse(saved) };
        }
        catch (e) { }
    }
    currentTheme = settings.theme;
    flowPaginated = settings.mode === 'paginated';
    applySettingsToUI(settings);
    applyTheme(currentTheme, settings);
    applyReaderSettings(settings);
}
function saveSettings(newSettings) {
    const settings = {
        theme: currentTheme,
        customBgColor: newSettings.customBgColor !== undefined ? newSettings.customBgColor : getCurrentCustomBgColor(),
        customTextColor: newSettings.customTextColor !== undefined ? newSettings.customTextColor : getCurrentCustomTextColor(),
        fontFamily: newSettings.fontFamily !== undefined ? newSettings.fontFamily : getCurrentFontFamily(),
        mode: flowPaginated ? 'paginated' : 'scrolled',
        fontSize: parseInt(newSettings.fontSize || defaultSettings.fontSize),
        lineHeight: parseFloat(newSettings.lineHeight || defaultSettings.lineHeight),
        paraSpacing: parseInt(newSettings.paraSpacing || defaultSettings.paraSpacing),
        paraIndent: newSettings.paraIndent !== undefined ? newSettings.paraIndent : defaultSettings.paraIndent,
        paddingH: parseInt(newSettings.paddingH || defaultSettings.paddingH)
    };
    localStorage.setItem(settingsKey, JSON.stringify(settings));
    return settings;
}
function applySettingsToUI(settings) {
    document.querySelectorAll('.theme-btn').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.theme === currentTheme);
    });
    document.querySelectorAll('.reader-switch-btn').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.mode === (flowPaginated ? 'paginated' : 'scrolled'));
    });
    const fontSizeSlider = document.getElementById('font-size-slider');
    const fontSizeValue = document.getElementById('font-size-value');
    if (fontSizeSlider) {
        fontSizeSlider.value = settings.fontSize;
        fontSizeValue.textContent = settings.fontSize + 'px';
    }
    const lineHeightSlider = document.getElementById('line-height-slider');
    const lineHeightValue = document.getElementById('line-height-value');
    if (lineHeightSlider) {
        lineHeightSlider.value = settings.lineHeight;
        lineHeightValue.textContent = settings.lineHeight;
    }
    const paraSpacingSlider = document.getElementById('para-spacing-slider');
    const paraSpacingValue = document.getElementById('para-spacing-value');
    if (paraSpacingSlider) {
        paraSpacingSlider.value = settings.paraSpacing;
        paraSpacingValue.textContent = settings.paraSpacing + 'px';
    }
    const paraIndentToggle = document.getElementById('para-indent-toggle');
    if (paraIndentToggle) {
        paraIndentToggle.classList.toggle('active', settings.paraIndent);
    }
    const paddingHSlider = document.getElementById('padding-h-slider');
    const paddingHValue = document.getElementById('padding-h-value');
    if (paddingHSlider) {
        paddingHSlider.value = settings.paddingH;
        paddingHValue.textContent = settings.paddingH + 'px';
    }
    const customBgColor = document.getElementById('custom-bg-color');
    if (customBgColor) {
        customBgColor.value = settings.customBgColor;
    }
    const customTextColor = document.getElementById('custom-text-color');
    if (customTextColor) {
        customTextColor.value = settings.customTextColor;
    }
    const fontFamilySelect = document.getElementById('font-family-select');
    if (fontFamilySelect) {
        fontFamilySelect.value = settings.fontFamily;
    }
}
let uiVisible = false;
const morePanel = document.getElementById('reader-more-panel');
const moreBtn = document.getElementById('more-settings-btn');
function setUI(visible) {
    if (visible) {
        toolbar.classList.add('show');
        controls.classList.add('show');
    }
    else {
        toolbar.classList.remove('show');
        controls.classList.remove('show');
        // 关闭主菜单时一并收起二级面板和目录
        morePanel.classList.remove('show');
        moreBtn.classList.remove('active');
        if (tocEl)
            tocEl.classList.remove('open');
    }
    uiVisible = visible;
}
setUI(false);
function showMenu() { setUI(true); }
function hideMenu() { setUI(false); }
function openToc() {
    if (tocEl)
        tocEl.classList.add('open');
    // 打开目录时收起更多设置面板，避免层叠混乱
    if (morePanel)
        morePanel.classList.remove('show');
    if (moreBtn)
        moreBtn.classList.remove('active');
    setUI(true);
}
function closeToc() {
    if (tocEl)
        tocEl.classList.remove('open');
    setUI(false);
}
function toggleMorePanel() {
    const isOpen = morePanel.classList.contains('show');
    if (isOpen) {
        morePanel.classList.remove('show');
        moreBtn.classList.remove('active');
    }
    else {
        morePanel.classList.add('show');
        moreBtn.classList.add('active');
    }
}
contentEl.addEventListener('click', function (e) {
    if (e.target.closest('#reader-toc') || e.target.closest('#reader-more-panel'))
        return;
    // 目录打开时点击内容区关闭目录
    if (tocEl && tocEl.classList.contains('open')) {
        closeToc();
        return;
    }
    const rect = contentEl.getBoundingClientRect();
    const clickX = e.clientX;
    const clickY = e.clientY;
    const centerX = rect.left + rect.width / 2;
    const centerY = rect.top + rect.height / 2;
    const tapRadius = Math.min(rect.width, rect.height) * 0.2;
    const distance = Math.sqrt(Math.pow(clickX - centerX, 2) + Math.pow(clickY - centerY, 2));
    if (distance < tapRadius) {
        uiVisible ? hideMenu() : showMenu();
    }
    else {
        if (uiVisible)
            hideMenu();
    }
});
document.getElementById('theme-btn').onclick = () => { uiVisible ? hideMenu() : showMenu(); };
document.getElementById('toc-btn').onclick = openToc;
document.getElementById('close-toc').onclick = closeToc;
moreBtn.onclick = toggleMorePanel;
document.getElementById('close-more-panel').onclick = () => {
    morePanel.classList.remove('show');
    moreBtn.classList.remove('active');
};
document.querySelectorAll('.theme-btn').forEach(btn => {
    btn.addEventListener('click', function () {
        document.querySelectorAll('.theme-btn').forEach(b => b.classList.remove('active'));
        this.classList.add('active');
        currentTheme = this.dataset.theme;
        const settings = {
            fontSize: getCurrentFontSize(),
            lineHeight: getCurrentLineHeight(),
            paraSpacing: getCurrentParaSpacing(),
            paraIndent: getCurrentParaIndent(),
            paddingH: getCurrentPaddingH(),
            customBgColor: presetThemes[currentTheme].bg,
            customTextColor: presetThemes[currentTheme].text,
            fontFamily: getCurrentFontFamily()
        };
        saveSettings(settings);
        applyTheme(currentTheme, settings);
        applyReaderSettings(settings);
        updateColorPickers(settings);
    });
});
function applyTheme(theme, settings) {
    if (!theme)
        return;
    const content = document.getElementById('reader-content');
    if (!content)
        return;
    content.classList.remove('theme-white', 'theme-eyecare', 'theme-parchment', 'theme-dark');
    switch (theme) {
        case 'white':
            content.classList.add('theme-white');
            break;
        case 'eyecare':
            content.classList.add('theme-eyecare');
            break;
        case 'parchment':
            content.classList.add('theme-parchment');
            break;
        case 'dark':
            content.classList.add('theme-dark');
            break;
    }
    const themeColors = presetThemes[theme] || { bg: '#ffffff', text: '#333333' };
    const bgColor = settings && settings.customBgColor !== undefined ? settings.customBgColor : themeColors.bg;
    const textColor = settings && settings.customTextColor !== undefined ? settings.customTextColor : themeColors.text;
    content.style.backgroundColor = bgColor;
    content.style.color = textColor;
}
function updateColorPickers(settings) {
    const customBgColor = document.getElementById('custom-bg-color');
    const customTextColor = document.getElementById('custom-text-color');
    if (customBgColor)
        customBgColor.value = settings.customBgColor;
    if (customTextColor)
        customTextColor.value = settings.customTextColor;
}
function getCurrentCustomBgColor() {
    const picker = document.getElementById('custom-bg-color');
    return picker ? picker.value : defaultSettings.customBgColor;
}
function getCurrentCustomTextColor() {
    const picker = document.getElementById('custom-text-color');
    return picker ? picker.value : defaultSettings.customTextColor;
}
function getCurrentFontFamily() {
    const select = document.getElementById('font-family-select');
    return select ? select.value : defaultSettings.fontFamily;
}
function getCurrentFontSize() {
    const slider = document.getElementById('font-size-slider');
    return slider ? slider.value : defaultSettings.fontSize;
}
function getCurrentLineHeight() {
    const slider = document.getElementById('line-height-slider');
    return slider ? slider.value : defaultSettings.lineHeight;
}
function getCurrentParaSpacing() {
    const slider = document.getElementById('para-spacing-slider');
    return slider ? slider.value : defaultSettings.paraSpacing;
}
function getCurrentParaIndent() {
    const toggle = document.getElementById('para-indent-toggle');
    return toggle ? toggle.classList.contains('active') : defaultSettings.paraIndent;
}
function getCurrentPaddingH() {
    const slider = document.getElementById('padding-h-slider');
    return slider ? slider.value : defaultSettings.paddingH;
}
document.querySelectorAll('.reader-switch-btn').forEach(btn => {
    btn.addEventListener('click', function () {
        document.querySelectorAll('.reader-switch-btn').forEach(b => b.classList.remove('active'));
        this.classList.add('active');
        flowPaginated = (this.dataset.mode === 'paginated');
        const settings = { fontSize: getCurrentFontSize(), lineHeight: getCurrentLineHeight(), paraSpacing: getCurrentParaSpacing(), paraIndent: getCurrentParaIndent(), paddingH: getCurrentPaddingH() };
        saveSettings(settings);
        isLoadingNext = false;
        jumpToChapter(currentIndex);
    });
});
function setupSlider(sliderId, valueId, suffix, settingKey) {
    const slider = document.getElementById(sliderId);
    const valueEl = document.getElementById(valueId);
    if (!slider || !valueEl)
        return;
    slider.addEventListener('input', function () {
        valueEl.textContent = this.value + suffix;
    });
    slider.addEventListener('change', function () {
        const settings = {
            fontSize: getCurrentFontSize(),
            lineHeight: getCurrentLineHeight(),
            paraSpacing: getCurrentParaSpacing(),
            paraIndent: getCurrentParaIndent(),
            paddingH: getCurrentPaddingH()
        };
        saveSettings(settings);
        applyReaderSettings(settings);
    });
}
function setupColorPickers() {
    const bgColorPicker = document.getElementById('custom-bg-color');
    const textColorPicker = document.getElementById('custom-text-color');
    bgColorPicker.addEventListener('change', function () {
        currentTheme = 'custom';
        document.querySelectorAll('.theme-btn').forEach(b => b.classList.remove('active'));
        const settings = {
            customBgColor: this.value,
            customTextColor: getCurrentCustomTextColor(),
            fontFamily: getCurrentFontFamily(),
            fontSize: getCurrentFontSize(),
            lineHeight: getCurrentLineHeight(),
            paraSpacing: getCurrentParaSpacing(),
            paraIndent: getCurrentParaIndent(),
            paddingH: getCurrentPaddingH()
        };
        saveSettings(settings);
        applyTheme('custom', settings);
        applyReaderSettings(settings);
    });
    textColorPicker.addEventListener('change', function () {
        currentTheme = 'custom';
        document.querySelectorAll('.theme-btn').forEach(b => b.classList.remove('active'));
        const settings = {
            customBgColor: getCurrentCustomBgColor(),
            customTextColor: this.value,
            fontFamily: getCurrentFontFamily(),
            fontSize: getCurrentFontSize(),
            lineHeight: getCurrentLineHeight(),
            paraSpacing: getCurrentParaSpacing(),
            paraIndent: getCurrentParaIndent(),
            paddingH: getCurrentPaddingH()
        };
        saveSettings(settings);
        applyTheme('custom', settings);
        applyReaderSettings(settings);
    });
}
function setupFontFamilySelect() {
    const select = document.getElementById('font-family-select');
    if (!select)
        return;
    select.addEventListener('change', function () {
        const settings = {
            fontFamily: this.value,
            fontSize: getCurrentFontSize(),
            lineHeight: getCurrentLineHeight(),
            paraSpacing: getCurrentParaSpacing(),
            paraIndent: getCurrentParaIndent(),
            paddingH: getCurrentPaddingH()
        };
        saveSettings(settings);
        applyReaderSettings(settings);
    });
}
function setupEncodingSelect() {
    const select = document.getElementById('encoding-select');
    if (!select)
        return;
    select.value = currentEncoding || 'auto';
    select.addEventListener('change', function () {
        // 'auto' 表示交给后端自动识别链；其余值透传给后端按指定编码解码
        currentEncoding = this.value === 'auto' ? '' : this.value;
        // 切换后：用新编码重渲染当前章，并重建目录（目录标题也依赖编码）
        loadContainer().catch(() => { }).finally(() => renderChapter(currentIndex));
    });
}
function setupParaIndentToggle() {
    const toggle = document.getElementById('para-indent-toggle');
    if (!toggle)
        return;
    toggle.addEventListener('click', function () {
        this.classList.toggle('active');
        const settings = {
            fontSize: getCurrentFontSize(),
            lineHeight: getCurrentLineHeight(),
            paraSpacing: getCurrentParaSpacing(),
            paraIndent: this.classList.contains('active'),
            paddingH: getCurrentPaddingH()
        };
        saveSettings(settings);
        applyReaderSettings(settings);
    });
}
function applyReaderSettings(settings) {
    const saved = localStorage.getItem(settingsKey);
    let currentSettings = defaultSettings;
    if (saved) {
        try {
            currentSettings = { ...defaultSettings, ...JSON.parse(saved) };
        }
        catch (e) { }
    }
    if (settings) {
        currentSettings = { ...currentSettings, ...settings };
    }
    const content = document.getElementById('reader-content');
    if (!content)
        return;
    const fontSize = currentSettings.fontSize || 16;
    const lineHeight = currentSettings.lineHeight || 1.8;
    const paraSpacing = currentSettings.paraSpacing || 16;
    const paraIndent = currentSettings.paraIndent !== undefined ? currentSettings.paraIndent : true;
    const paddingH = currentSettings.paddingH || 24;
    const fontFamily = currentSettings.fontFamily || defaultSettings.fontFamily;
    const bgColor = currentSettings.customBgColor || '#ffffff';
    const textColor = currentSettings.customTextColor || '#333333';
    content.style.fontSize = fontSize + 'px';
    content.style.lineHeight = lineHeight;
    content.style.fontFamily = fontFamily;
    // 上下 padding 较小，让文本尽量占据整个阅读器（toolbar/controls 已改为浮动定位）
    content.style.padding = `20px ${paddingH}px 20px`;
    content.style.maxWidth = 'none';
    content.style.margin = '0';
    content.style.backgroundColor = bgColor;
    content.style.color = textColor;
    content.querySelectorAll('p').forEach(p => {
        if (paraIndent) {
            p.style.textIndent = '2em';
        }
        else {
            p.style.textIndent = '0';
        }
        p.style.marginBottom = paraSpacing + 'px';
        p.style.color = textColor;
    });
    content.querySelectorAll('h1, h2, h3, h4, h5, h6').forEach(h => {
        h.style.textIndent = '0';
        h.style.marginBottom = (paraSpacing * 0.5) + 'px';
        h.style.color = textColor;
    });
}
document.getElementById('prev-chapter').onclick = () => { if (currentIndex > 0)
    jumpToChapter(currentIndex - 1); };
document.getElementById('next-chapter').onclick = () => { if (currentIndex < navData.length - 1)
    jumpToChapter(currentIndex + 1); };
document.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowLeft')
        document.getElementById('prev-chapter').click();
    if (e.key === 'ArrowRight')
        document.getElementById('next-chapter').click();
});
let touchStartX = 0, touchStartY = 0, touchMoved = false;
contentEl.addEventListener('touchstart', e => {
    touchStartX = e.touches[0].clientX;
    touchStartY = e.touches[0].clientY;
    touchMoved = false;
}, { passive: true });
contentEl.addEventListener('touchmove', e => {
    const diffX = Math.abs(e.touches[0].clientX - touchStartX);
    const diffY = Math.abs(e.touches[0].clientY - touchStartY);
    if (diffX > 10 || diffY > 10) {
        touchMoved = true;
    }
}, { passive: true });
// 移动端浏览器 UI 隐藏：内容向下滚动时同步滚动 body，触发 Via/Edge 隐藏地址栏
let lastContentScrollTop = 0;
contentEl.addEventListener('scroll', function () {
    const st = contentEl.scrollTop;
    if (st > lastContentScrollTop && st > 10) {
        window.scrollTo(0, 1);
    }
    else if (st < lastContentScrollTop && st < 10) {
        window.scrollTo(0, 0);
    }
    lastContentScrollTop = st <= 0 ? 0 : st;
}, { passive: true });
contentEl.addEventListener('touchend', e => {
    const diffX = touchStartX - e.changedTouches[0].clientX;
    const diffY = Math.abs(e.changedTouches[0].clientY - touchStartY);
    if (touchMoved) {
        setUI(false);
        hideMenu();
    }
    if (flowPaginated && Math.abs(diffX) > 50 && diffY < 40) {
        if (diffX > 0)
            goToNextPage();
        else
            goToPrevPage();
    }
});
function paginateContent() {
    if (!flowPaginated)
        return;
    const wrapper = contentEl.querySelector('.pages-wrapper');
    if (!wrapper)
        return;
    // 重新计算总页数：内容总宽度 / 可见宽度
    const pageWidth = wrapper.clientWidth;
    const totalWidth = wrapper.scrollWidth;
    totalPages = Math.max(1, Math.ceil(totalWidth / pageWidth));
    currentPage = Math.min(currentPage, totalPages - 1);
    updatePagination();
}
function updatePagination() {
    const wrapper = contentEl.querySelector('.pages-wrapper');
    if (!wrapper)
        return;
    // 每页移动一个 wrapper 可见宽度的距离
    const pageWidth = wrapper.clientWidth;
    wrapper.style.transform = `translateX(-${currentPage * pageWidth}px)`;
    updateProgress(); // 翻页后刷新进度条（按字符占比）
}
// 窗口尺寸变化时重新分页（如手机屏幕旋转）
let resizeTimer = null;
window.addEventListener('resize', () => {
    if (!flowPaginated)
        return;
    if (resizeTimer)
        clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
        const wrapper = contentEl.querySelector('.pages-wrapper');
        if (!wrapper)
            return;
        const pageWidth = wrapper.clientWidth;
        const totalWidth = wrapper.scrollWidth;
        const newTotal = Math.max(1, Math.ceil(totalWidth / pageWidth));
        // 保持当前阅读位置大致不变
        if (currentPage > newTotal - 1)
            currentPage = newTotal - 1;
        totalPages = newTotal;
        updatePagination();
    }, 200);
});
function goToNextPage() {
    if (currentPage < totalPages - 1) {
        currentPage++;
        updatePagination();
    }
    else if (currentIndex < navData.length - 1) {
        jumpToChapter(currentIndex + 1);
    }
}
function goToPrevPage() {
    if (currentPage > 0) {
        currentPage--;
        updatePagination();
    }
    else if (currentIndex > 0) {
        jumpToChapter(currentIndex - 1, true);
    }
}
// ===== 全文字符占比进度系统 =====
// 根据容器返回的 navData（含 length 字段）和已加载章节的 X-Chapter-Length 重建 charStartByIndex / totalLength
function rebuildChapterMap() {
    totalLength = 0;
    charStartByIndex = {};
    const flat = []; // [{index,length}]
    // 扁平化 navData（含嵌套子节点），每章只计一次（按 index 去重）
    const seenIdx = new Set();
    const collect = (nodes) => {
        (nodes || []).forEach(n => {
            if (n.index !== undefined && !seenIdx.has(n.index)) {
                seenIdx.add(n.index);
                const len = chapterLengths[n.index] || (n.length || 0);
                flat.push({ index: n.index, length: len });
            }
            if (n.children && n.children.length)
                collect(n.children);
        });
    };
    collect(navData);
    flat.sort((a, b) => a.index - b.index);
    let acc = 0;
    flat.forEach(c => {
        charStartByIndex[c.index] = acc;
        acc += c.length;
    });
    totalLength = acc;
    // 兜底：容器未提供精确长度（超过上限/EPUB 无 NCX）时，退回到按章节数等权计算
    if (totalLength <= 0 && flat.length > 0) {
        acc = 0;
        flat.forEach(c => {
            charStartByIndex[c.index] = acc;
            acc += 1;
        });
        totalLength = acc;
    }
}
// 返回当前阅读位置的全局字符偏移量
function getGlobalOffset() {
    if (totalLength <= 0)
        return 0;
    if (flowPaginated) {
        const len = chapterLengths[currentIndex] || (charStartByIndex[currentIndex + 1] !== undefined
            ? charStartByIndex[currentIndex + 1] - (charStartByIndex[currentIndex] || 0) : 0);
        const effectiveLen = len;
        const pageFrac = totalPages > 1 ? currentPage / totalPages : 0;
        const start = charStartByIndex[currentIndex] || 0;
        return start + pageFrac * effectiveLen;
    }
    // 滚动模式：找视口顶部的章节块
    const blocks = contentEl.querySelectorAll('.reader-chapter');
    if (!blocks.length)
        return charStartByIndex[currentIndex] || 0;
    const scrollTop = contentEl.scrollTop;
    const containerTop = contentEl.getBoundingClientRect().top;
    let visIdx = 0, visBlock = blocks[0];
    for (let i = 0; i < blocks.length; i++) {
        const blockTop = blocks[i].getBoundingClientRect().top - containerTop + scrollTop;
        if (blockTop <= scrollTop + 10) {
            visIdx = i;
            visBlock = blocks[i];
        }
        else
            break;
    }
    const ci = parseInt(visBlock.dataset.index, 10);
    if (isNaN(ci))
        return charStartByIndex[currentIndex] || 0;
    const blockTop = visBlock.getBoundingClientRect().top - containerTop + scrollTop;
    const blockH = visBlock.offsetHeight || 1;
    const withinFrac = Math.max(0, Math.min(1, (scrollTop - blockTop) / blockH));
    const clen = chapterLengths[ci] || (visBlock.dataset.length ? parseInt(visBlock.dataset.length, 10) : 0);
    const start = charStartByIndex[ci] || 0;
    return start + withinFrac * (clen || 0);
}
// 更新进度条填充与百分比文字
function updateProgress() {
    const offset = getGlobalOffset();
    let pct = totalLength > 0 ? (offset / totalLength) * 100 : 0;
    pct = Math.max(0, Math.min(100, pct));
    if (progressInd)
        progressInd.innerText = Math.floor(pct) + '%';
    setRail(pct);
}
function setRail(pct) {
    const fill = document.getElementById('reader-progress-fill');
    const thumb = document.getElementById('reader-progress-thumb');
    if (fill)
        fill.style.width = pct + '%';
    if (thumb)
        thumb.style.left = pct + '%';
}
// 拖拽进度条 → 跳转到指定百分比位置
function seekToPercent(pct) {
    if (totalLength <= 0)
        return;
    const targetOffset = (pct / 100) * totalLength;
    // 在 charStartByIndex 中二分查找目标章节
    const entries = Object.entries(charStartByIndex).sort((a, b) => a[0] - b[0]);
    let targetIdx = 0;
    for (let i = 0; i < entries.length; i++) {
        const idx = parseInt(entries[i][0]);
        const start = entries[i][1];
        const len = chapterLengths[idx] || 0;
        if (len <= 0)
            continue;
        if (targetOffset < start + len) {
            targetIdx = idx;
            break;
        }
        targetIdx = idx;
    }
    if (targetIdx < 0)
        targetIdx = 0;
    const targetStart = charStartByIndex[targetIdx] || 0;
    const targetLen = chapterLengths[targetIdx] || 1;
    const withinFrac = Math.max(0, Math.min(1, (targetOffset - targetStart) / targetLen));
    pendingSeek = { pct: pct, withinFrac: withinFrac, targetIndex: targetIdx };
    jumpToChapter(targetIdx);
}
// 在 renderChapter 渲染完成后应用待定的跳转位置
function applySeek() {
    if (!pendingSeek)
        return;
    const ps = pendingSeek;
    pendingSeek = null;
    if (ps.targetIndex !== currentIndex)
        return; // chapter还没匹配（理论上跳转后 currentIndex 已更新）
    if (flowPaginated) {
        currentPage = Math.round(ps.withinFrac * (totalPages - 1));
        currentPage = Math.max(currentPage, 0);
        updatePagination();
    }
    else {
        const block = contentEl.querySelector('.reader-chapter[data-index="' + currentIndex + '"]');
        if (block) {
            const scrollTop = contentEl.scrollTop;
            const containerTop = contentEl.getBoundingClientRect().top;
            const blockTop = block.getBoundingClientRect().top - containerTop + scrollTop;
            contentEl.scrollTop = blockTop + ps.withinFrac * block.offsetHeight;
        }
    }
}
// ---- 进度条拖拽事件（Pointer Events，兼容鼠标/触摸） ----
function setupProgressRail() {
    const bar = document.getElementById('reader-progress-bar');
    if (!bar)
        return;
    let dragging = false;
    function pctFromEvent(e) {
        const rect = bar.getBoundingClientRect();
        const x = (e.clientX !== undefined ? e.clientX : (e.touches && e.touches.length ? e.touches[0].clientX : 0));
        return Math.max(0, Math.min(1, (x - rect.left) / rect.width)) * 100;
    }
    bar.addEventListener('pointerdown', function (e) {
        dragging = true;
        bar.setPointerCapture && bar.setPointerCapture(e.pointerId);
        e.preventDefault();
        // 不在此处 seek（容易触发 jumpToChapter 导致 renderChapter 并发问题），等 pointerup
    });
    bar.addEventListener('pointermove', function (e) {
        if (!dragging)
            return;
        const p = pctFromEvent(e);
        setRail(p);
        if (progressInd)
            progressInd.innerText = Math.floor(p) + '%';
        e.preventDefault();
    });
    bar.addEventListener('pointerup', function (e) {
        if (!dragging)
            return;
        dragging = false;
        const p = pctFromEvent(e);
        seekToPercent(p);
    });
    bar.addEventListener('pointercancel', function (e) {
        dragging = false;
    });
    // 允许直接点击跳转（无拖拽）
    bar.addEventListener('click', function (e) {
        if (dragging)
            return;
        const p = pctFromEvent(e);
        seekToPercent(p);
    });
}
function buildTocDom(nodes) {
    tocList.innerHTML = '';
    nodes.forEach(node => {
        const div = document.createElement('div');
        div.className = 'toc-item';
        div.style.paddingLeft = (node.level * 15 + 10) + 'px';
        div.innerText = node.label;
        div.onclick = () => {
            if (node.index !== undefined) {
                jumpToChapter(node.index);
            }
            closeToc();
        };
        tocList.appendChild(div);
        if (node.children && node.children.length > 0)
            buildTocDom(node.children);
    });
}
function jumpToChapter(index, goToLastPage = false) {
    currentIndex = index;
    currentPage = 0;
    isLoadingNext = false;
    renderChapter(index, goToLastPage);
    persistProgress(index);
    updateProgress();
    if (typeof recordRecentVisit === 'function') {
        recordRecentVisit('book', bookPath, decodeURIComponent(bookPath.split('/').pop()), '', index, navData.length);
    }
}
contentEl.addEventListener('scroll', () => {
    if (flowPaginated)
        return;
    updateProgress(); // 滚动时实时更新进度条
    if (isLoadingNext)
        return;
    const scrollHeight = contentEl.scrollHeight;
    const scrollTop = contentEl.scrollTop;
    const clientHeight = contentEl.clientHeight;
    if (scrollHeight - scrollTop - clientHeight < 100) {
        if (currentIndex < navData.length - 1) {
            isLoadingNext = true;
            appendNextChapter(currentIndex + 1);
        }
    }
});
async function appendNextChapter(index) {
    try {
        const resp = await fetch(chapterUrl(index));
        if (!resp.ok)
            throw new Error('加载失败');
        const html = await resp.text();
        // 记录本章实际字符长度
        const chapLenHdr = resp.headers.get('X-Chapter-Length');
        if (chapLenHdr)
            chapterLengths[index] = parseInt(chapLenHdr, 10);
        const tempDiv = document.createElement('div');
        tempDiv.className = 'reader-chapter';
        tempDiv.dataset.index = index;
        tempDiv.dataset.length = chapterLengths[index] || '0';
        tempDiv.innerHTML = html;
        const saved = localStorage.getItem(settingsKey);
        let settings = defaultSettings;
        if (saved) {
            try {
                settings = { ...defaultSettings, ...JSON.parse(saved) };
            }
            catch (e) { }
        }
        const textColor = settings.customTextColor || '#333333';
        tempDiv.querySelectorAll('p').forEach(p => {
            if (settings.paraIndent) {
                p.style.textIndent = '2em';
            }
            else {
                p.style.textIndent = '0';
            }
            p.style.marginBottom = (settings.paraSpacing || 16) + 'px';
            p.style.color = textColor;
        });
        contentEl.appendChild(tempDiv);
        currentIndex = index;
        persistProgress(currentIndex);
        updateProgress();
        isLoadingNext = false;
    }
    catch (e) {
        isLoadingNext = false;
    }
}
async function renderChapter(index, goToLastPage = false) {
    contentEl.innerHTML = '<div class="reader-loading"><div class="loader-ring"></div><div class="loader-text">加载中...</div></div>';
    try {
        const resp = await fetch(chapterUrl(index));
        if (!resp.ok) {
            const err = await resp.json().catch(() => ({ error: '章节加载失败' }));
            throw new Error(err.error || `HTTP ${resp.status}`);
        }
        const html = await resp.text();
        // 记录本章实际字符长度（用于进度计算）
        const chapLenHdr = resp.headers.get('X-Chapter-Length');
        if (chapLenHdr)
            chapterLengths[index] = parseInt(chapLenHdr, 10);
        currentChapterContent = html;
        if (flowPaginated) {
            // 翻页模式：将整章内容放入多栏容器，每栏宽度=可见宽度，高度=可见高度
            contentEl.classList.add('is-paginated');
            contentEl.style.overflow = 'hidden';
            contentEl.innerHTML = `<div class="pages-wrapper"><div class="reader-chapter" data-index="${index}" data-length="${chapterLengths[index] || 0}">${html}</div></div>`;
            applyReaderSettings();
            const wrapper = contentEl.querySelector('.pages-wrapper');
            requestAnimationFrame(() => {
                const pageWidth = wrapper.clientWidth;
                const totalWidth = wrapper.scrollWidth;
                totalPages = Math.max(1, Math.ceil(totalWidth / pageWidth));
                currentPage = goToLastPage ? totalPages - 1 : 0;
                updatePagination();
                applySeek(); // 渲染完成 → 应用待定的拖拽跳转位置
            });
        }
        else {
            contentEl.classList.remove('is-paginated');
            contentEl.style.overflowY = 'auto';
            contentEl.innerHTML = `<div class="reader-chapter" data-index="${index}" data-length="${chapterLengths[index] || 0}">${html}</div>`;
            applyReaderSettings();
            applySeek(); // 滚动模式 → 立即应用拖拽跳转位置
        }
        persistProgress(index);
        updateProgress();
        if (flowPaginated && index + 1 < navData.length) {
            fetch(chapterUrl(index + 1)).catch(() => { });
        }
    }
    catch (e) {
        contentEl.innerHTML = `<div class="reader-error">${e.message}</div>`;
    }
}
async function loadContainer() {
    let url = `/api/books/container/${encodeURIComponent(bookPath)}`;
    if (currentEncoding)
        url += `?encoding=${encodeURIComponent(currentEncoding)}`;
    const resp = await fetch(url);
    if (!resp.ok) {
        const errData = await resp.json().catch(() => ({ error: '无法获取目录' }));
        throw new Error(errData.error || `HTTP ${resp.status}`);
    }
    const data = await resp.json();
    if (!data || !data.nav)
        throw new Error('目录数据无效');
    navData = data.nav;
    // 用容器返回的 length / totalLength 初始化进度计算
    if (typeof data.totalLength === 'number' && data.totalLength > 0) {
        totalLength = data.totalLength;
    }
    rebuildChapterMap();
    buildTocDom(navData);
}
async function initReader() {
    try {
        await loadContainer();
        // 恢复进度：服务端 SQL 记录优先（跨设备继承），失败/无记录回退 localStorage
        let startIndex = 0;
        let serverChapter = null;
        try {
            const pr = await fetch('/api/books/progress?path=' + encodeURIComponent(bookPath));
            if (pr.ok) {
                const pd = await pr.json();
                if (pd && pd.success && pd.progress && typeof pd.progress.chapter === 'number') {
                    serverChapter = pd.progress.chapter;
                }
            }
        }
        catch (e) { }
        if (serverChapter !== null && serverChapter >= 0 && serverChapter < navData.length) {
            startIndex = serverChapter;
        }
        else {
            const saved = localStorage.getItem(storageKey);
            startIndex = saved ? parseInt(saved) : 0;
        }
        currentIndex = startIndex >= navData.length ? 0 : startIndex;
        loadSettings();
        setupSlider('font-size-slider', 'font-size-value', 'px', 'fontSize');
        setupSlider('line-height-slider', 'line-height-value', '', 'lineHeight');
        setupSlider('para-spacing-slider', 'para-spacing-value', 'px', 'paraSpacing');
        setupSlider('padding-h-slider', 'padding-h-value', 'px', 'paddingH');
        setupParaIndentToggle();
        setupColorPickers();
        setupFontFamilySelect();
        setupEncodingSelect();
        setupProgressRail();
        renderChapter(currentIndex);
    }
    catch (e) {
        contentEl.innerHTML = `<div class="reader-error">${e.message}</div>`;
    }
}
initReader();
// ===== 阅读器快捷键 =====
(function () {
    if (window.shortcutManager) {
        shortcutManager.setContext('reader');
        shortcutManager.register('reader', 'space', function () {
            if (flowPaginated) {
                goToNextPage();
            }
            else {
                document.getElementById('next-chapter').click();
            }
        }, '下一页');
        shortcutManager.register('reader', 'arrowleft', function () {
            if (flowPaginated) {
                goToPrevPage();
            }
            else {
                document.getElementById('prev-chapter').click();
            }
        }, '上一页');
        shortcutManager.register('reader', 'arrowright', function () {
            if (flowPaginated) {
                goToNextPage();
            }
            else {
                document.getElementById('next-chapter').click();
            }
        }, '下一页');
        shortcutManager.register('reader', 'arrowup', function () {
            if (flowPaginated) {
                goToPrevPage();
            }
            else {
                document.getElementById('prev-chapter').click();
            }
        }, '上一页');
        shortcutManager.register('reader', 'arrowdown', function () {
            if (flowPaginated) {
                goToNextPage();
            }
            else {
                document.getElementById('next-chapter').click();
            }
        }, '下一页');
        shortcutManager.register('reader', 'escape', function () {
            hideMenu();
            if (document.fullscreenElement) {
                document.exitFullscreen().catch(function () { });
            }
        }, '退出全屏');
        // 与工具栏「全屏」按钮共用同一实现（toggleReaderFullscreen 定义见文件末尾）
        shortcutManager.register('reader', 'f', function () {
            toggleReaderFullscreen();
        }, '全屏切换');
        shortcutManager.register('reader', 'c', function () {
            if (tocEl && tocEl.classList.contains('open')) {
                closeToc();
            }
            else {
                openToc();
            }
        }, '切换目录');
        shortcutManager.register('reader', 't', function () {
            showMenu();
        }, '切换主题');
    }
    // ===== 加入书架（阅读器内）=====
    var rsPop = document.getElementById('reader-shelf-pop');
    var rsStatus = '';
    var rsAddBtn = document.getElementById('reader-add-shelf-btn');
    if (rsAddBtn)
        rsAddBtn.onclick = function () {
            if (!rsPop)
                return;
            var sel = document.getElementById('reader-shelf-category');
            sel.innerHTML = '<option value="">请选择分类</option>';
            fetch('/api/books/shelf').then(function (r) { return r.json(); }).then(function (d) {
                if (d.success)
                    (d.categories || []).forEach(function (c) {
                        var o = document.createElement('option');
                        o.value = c.id;
                        o.textContent = c.name;
                        sel.appendChild(o);
                    });
            }).catch(function (e) { console.error('加载书架分类失败:', e); });
            rsStatus = '';
            document.querySelectorAll('#reader-shelf-status .rs-status-opt').forEach(function (o) { o.classList.remove('active'); });
            var err = document.getElementById('reader-shelf-error');
            if (err)
                err.style.display = 'none';
            rsPop.classList.toggle('dark', currentTheme === 'dark');
            rsPop.classList.add('active');
        };
    var rsClose = document.getElementById('reader-shelf-close');
    if (rsClose)
        rsClose.onclick = function () { if (rsPop)
            rsPop.classList.remove('active'); };
    var rsCancel = document.getElementById('reader-shelf-cancel');
    if (rsCancel)
        rsCancel.onclick = function () { if (rsPop)
            rsPop.classList.remove('active'); };
    if (rsPop)
        rsPop.addEventListener('click', function (e) { if (e.target === rsPop)
            rsPop.classList.remove('active'); });
    document.querySelectorAll('#reader-shelf-status .rs-status-opt').forEach(function (o) {
        o.addEventListener('click', function () {
            rsStatus = (rsStatus === o.dataset.status) ? '' : o.dataset.status;
            document.querySelectorAll('#reader-shelf-status .rs-status-opt').forEach(function (x) {
                x.classList.toggle('active', x.dataset.status === rsStatus);
            });
        });
    });
    var rsConfirm = document.getElementById('reader-shelf-confirm');
    if (rsConfirm)
        rsConfirm.onclick = function () {
            var sel = document.getElementById('reader-shelf-category');
            var categoryId = sel.value;
            var err = document.getElementById('reader-shelf-error');
            if (!categoryId) {
                if (err) {
                    err.textContent = '请选择分类';
                    err.style.display = 'block';
                }
                return;
            }
            fetch('/api/books/shelf/add', {
                method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
                body: JSON.stringify({ path: bookPath, category_id: categoryId, status: rsStatus || null })
            })
                .then(function (r) { if (!r.ok)
                throw Error('HTTP ' + r.status); return r.json(); })
                .then(function (d) {
                if (d.success) {
                    if (rsPop)
                        rsPop.classList.remove('active');
                    readerShelfToast('已加入书架');
                }
                else {
                    if (err) {
                        err.textContent = d.error || '加入失败';
                        err.style.display = 'block';
                    }
                }
            })
                .catch(function (e) { console.error('加入书架失败:', e); if (err) {
                err.textContent = '加入失败: ' + e.message;
                err.style.display = 'block';
            } });
        };
    function readerShelfToast(msg) {
        var t = document.getElementById('reader-shelf-toast');
        if (!t) {
            t = document.createElement('div');
            t.id = 'reader-shelf-toast';
            t.style.cssText = 'position:fixed;left:50%;bottom:80px;transform:translateX(-50%);background:rgba(0,0,0,.82);color:#fff;padding:10px 18px;border-radius:8px;z-index:60;font-size:14px;transition:opacity .3s;';
            document.body.appendChild(t);
        }
        t.textContent = msg;
        t.style.opacity = '1';
        setTimeout(function () { t.style.opacity = '0'; }, 1500);
    }
    // ===== 全屏阅读 =====
    // 入口：工具栏「全屏」按钮（#reader-fullscreen-btn）+ 键盘 F 键（两者共用本实现）。
    //
    // 平台差异（决定了手机上真正可行的路径）：
    //   · Android Chrome / 桌面浏览器：支持 Fullscreen API，可隐藏地址栏与系统栏；
    //   · iPhone 的 Safari：**不支持任意元素全屏**（只支持 <video>），网页无法隐藏
    //     地址栏 —— 唯一可行途径是「分享 → 添加到主屏幕」，从主屏图标以 standalone
    //     模式启动（见 layout.html 的 apple-mobile-web-app-* 与 manifest.json 的
    //     display:"standalone"）。因此在不支持的浏览器上给出明确引导而非静默失败。
    function readerFsElement() {
        return document.fullscreenElement || document.webkitFullscreenElement || null;
    }
    function readerFullscreenSupported() {
        var el = document.documentElement;
        return !!(el.requestFullscreen || el.webkitRequestFullscreen);
    }
    function syncReaderFullscreenUi() {
        var isFs = !!readerFsElement();
        var label = document.getElementById('reader-fullscreen-label');
        if (label)
            label.textContent = isFs ? '退出' : '全屏';
        var btn = document.getElementById('reader-fullscreen-btn');
        if (btn)
            btn.classList.toggle('active', isFs);
    }
    function toggleReaderFullscreen() {
        if (!readerFullscreenSupported()) {
            readerFsToast('当前浏览器不支持网页全屏。iPhone 请在 Safari 中点击「分享 → 添加到主屏幕」，' +
                '之后从主屏图标打开即为全屏阅读（无地址栏）。');
            return;
        }
        try {
            if (readerFsElement()) {
                var exit = document.exitFullscreen || document.webkitExitFullscreen;
                var pr = exit.call(document);
                if (pr && pr.catch)
                    pr.catch(function () { });
            }
            else {
                var el = document.documentElement;
                var req = el.requestFullscreen || el.webkitRequestFullscreen;
                var p = req.call(el);
                if (p && p.catch)
                    p.catch(function () { });
            }
        }
        catch (e) {
            readerFsToast('全屏切换失败：' + (e && e.message ? e.message : e));
        }
    }
    // 轻量提示（阅读器内不与全屏/主题耦合，自建浮层）
    function readerFsToast(msg) {
        var t = document.getElementById('reader-fs-toast');
        if (!t) {
            t = document.createElement('div');
            t.id = 'reader-fs-toast';
            t.style.cssText = 'position:fixed;left:50%;bottom:34%;transform:translateX(-50%);' +
                'max-width:82%;padding:10px 16px;border-radius:10px;background:rgba(0,0,0,.84);' +
                'color:#fff;font-size:13px;line-height:1.6;text-align:center;z-index:9999;' +
                'transition:opacity .3s;opacity:0;pointer-events:none;';
            document.body.appendChild(t);
        }
        t.textContent = msg;
        t.style.opacity = '1';
        clearTimeout(readerFsToast._timer);
        readerFsToast._timer = setTimeout(function () { t.style.opacity = '0'; }, 4200);
    }
    (function bindReaderFullscreen() {
        var btn = document.getElementById('reader-fullscreen-btn');
        if (btn)
            btn.onclick = toggleReaderFullscreen;
        // 通过 Esc / 系统手势退出全屏时同步按钮文案与高亮
        document.addEventListener('fullscreenchange', syncReaderFullscreenUi);
        document.addEventListener('webkitfullscreenchange', syncReaderFullscreenUi);
        syncReaderFullscreenUi();
    })();
})();
