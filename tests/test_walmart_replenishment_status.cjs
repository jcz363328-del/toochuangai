const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../templates/运营部/daily_replenishment_operation.html'), 'utf8');
const start = source.indexOf('    function statusEntries(');
const end = source.indexOf('    function skuStatusLabels(', start);
const markStart = source.indexOf('    const MARK_LABELS =');
const markEnd = source.indexOf('    const DAY_COLS', markStart);
const conf = {showReplenishmentStatus: true};
let marks = {};
const statusEntries = new Function('CONF', 'stylesAt', 'num', 'cellOf',
    source.slice(markStart, markEnd) + source.slice(start, end) + '; return statusEntries;'
)(conf, () => marks, value => Number(value) || 0, (row, key) => row[key]);
const base = {'总库存': 500, '待到货': 0, '日均销量': 10, '含待到货量的可售天数': 50, '订货量': 0};
const labels = (overrides = {}) => statusEntries({...base, ...overrides}, 0).map(item => item.text);

assert.deepEqual(labels(), ['暂无需补货']);
assert.deepEqual(labels({'日均销量': null, '订货量': null}), ['待补录销量']);
assert.deepEqual(labels({'日均销量': 0}), ['无销量']);
assert.deepEqual(labels({'待到货': 100}), ['待到货']);
assert.deepEqual(labels({'日均销量': null, '订货量': null, '待到货': 100}), ['待补录销量', '待到货']);
assert.deepEqual(labels({'总库存': 0, '含待到货量的可售天数': 0, '订货量': 200}), ['断货', '待下单']);
assert.deepEqual(labels({'含待到货量的可售天数': 10}), ['低库存']);
marks = {'3': ['mark-clearance', 'mark-ocean', 'mark-expedite']};
assert.deepEqual(labels({'订货量': 200}), ['清货', '催货', '海运 SKU']);
marks = {};
conf.showReplenishmentStatus = false;
assert.deepEqual(labels(), []); // Other platforms retain their existing status rules.
assert.deepEqual(labels({'日均销量': null, '订货量': null, '待到货': 100}), []);
assert.deepEqual(labels({'订货量': 100}), ['待下单']);
console.log('PASS: Walmart status labels and existing platform behavior');
