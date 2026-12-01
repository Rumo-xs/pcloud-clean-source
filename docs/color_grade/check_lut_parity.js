// LUT 双端一致性校验：前端内置 LUT 函数 vs Python 烘焙网格
// 用法: node docs/color_grade/check_lut_parity.js
global.window = {};
require('./output/transparency_presets.js');
const LUTS = global.window.TRANSPARENCY_LUTS;
const data = require('./output/lut_grid.json');

let worst = 0, worstKey = '', worstAt = null;
const perKey = {};
for (const key of Object.keys(data.expected)) {
    const fn = LUTS[key].fn;
    let w = 0;
    data.grid.forEach(function (g, i) {
        const o = fn(g[0], g[1], g[2]);
        for (let c = 0; c < 3; c++) {
            const d = Math.abs(o[c] - data.expected[key][i][c]);
            if (d > w) { w = d; }
            if (d > worst) { worst = d; worstKey = key; worstAt = [g, i, c]; }
        }
    });
    perKey[key] = w;
}
console.log('采样点:', data.grid.length, '  LUT 数:', Object.keys(data.expected).length);
for (const k of Object.keys(perKey)) {
    console.log('  ' + k.padEnd(12), 'max |JS - PY| =', perKey[k].toExponential(3),
        perKey[k] < 5e-4 ? 'OK(<5e-4)' : 'FAIL');
}
console.log('总体最大偏差:', worst.toExponential(3), worstKey, JSON.stringify(worstAt));
process.exit(worst < 5e-4 ? 0 : 1);
