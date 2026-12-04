const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../templates/运营部/daily_replenishment_operation.html'), 'utf8');
const start = source.indexOf('    function seaRecommendationMetrics');
const end = source.indexOf('    function seaSalesSparkline', start);
const metrics = new Function(source.slice(start, end) + '; return seaRecommendationMetrics;')();
const columns = ['SKU', '运营', '店铺', '分类', 'FBA可售量', '可售量对应的可售天数', '含待到货量的可售天数'];
const main = ['SKU-A', '测试运营', '1', 'A', 500, 25, 60];
const sheet = {columns: ['SKU', ...Array.from({length: 15}, (_, i) => `2026-11-${16 + i}`)]};
const item = {sku: 'SKU-A', avg_daily_sales: 40};
const trend = (first, previous, recent) => ['SKU-A', first, ...Array(7).fill(previous), ...Array(7).fill(recent)];

// Seven-day windows are adjacent, excluding the oldest (15th) day.
const rising = metrics(item, columns, main, sheet, trend(9999, 10, 20));
assert.equal(rising.daily7, 20);
assert.equal(rising.previous7, 70);
assert.equal(rising.change, 100);
assert.equal(rising.direction, 'up');
assert.equal(rising.total15, 10209);
assert.equal(rising.avg_daily_sales, 40); // Keep the original 30-day admission metric.
assert.equal(rising.fba, 500);
assert.equal(rising.fbaDays, 25); // Retain the snapshot's coverage basis.
assert.equal(rising.inventoryDays, 60);
assert.equal(rising.category, 'A');

const falling = metrics(item, columns, main, sheet, trend(0, 20, 10));
assert.equal(falling.change, -50);
assert.equal(falling.direction, 'down');
const fresh = metrics(item, columns, main, sheet, trend(0, 0, 10));
assert.equal(fresh.change, null); // No infinity or misleading percentage against zero.
assert.equal(fresh.direction, 'up');
const zero = metrics(item, columns, main, sheet, trend(0, 0, 0));
assert.equal(zero.daily7, 0);
assert.equal(zero.direction, 'flat');

for (const incomplete of [undefined, ['SKU-A'], ['SKU-A', ...Array(14).fill(3)], ['SKU-A', '', ...Array(14).fill(3)], ['SKU-A', 'bad', ...Array(14).fill(3)]]) {
    const missing = metrics(item, columns, undefined, sheet, incomplete);
    assert.equal(missing.daily7, null);
    assert.equal(missing.change, null);
    assert.equal(missing.direction, 'missing');
    assert.equal(missing.fba, null);
    assert.equal(missing.fbaDays, null);
    assert.deepEqual(missing.days, []);
}
assert.equal(metrics(item, [], [], undefined, undefined).inventoryDays, null);
console.log('PASS: adjacent weekly windows, growth/decline/zero, snapshot coverage, missing data and legacy snapshots');
