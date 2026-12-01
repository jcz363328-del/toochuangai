const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../templates/运营部/daily_replenishment_operation.html'), 'utf8');
const start = source.indexOf('    async function applyQuantityUpdates');
const end = source.indexOf('    async function restoreOperationParameters', start);
const build = new Function('state', 'load', 'resetQuantityTracking', 'renderAll', 'saveLocalCache', 'restoreSheetPreferences',
    'const MAIN_SHEET = "日常补货", CONF = {}, preferencesSheets = {}, sheetRequests = new Map(); let snapshotEpoch = 0; '
    + source.slice(start, end) + '; return applyQuantityUpdates;');

async function run() {
    const errorStart = source.indexOf('    function refreshFailed');
    const errorEnd = source.indexOf('    async function poll', errorStart);
    const banner = {hidden: true, textContent: ''};
    const fail = new Function('el', 'setStatus', 'toast', 'restoreRefresh',
        source.slice(errorStart, errorEnd) + '; return refreshFailed;')(
            {refreshError: banner}, () => {}, () => {}, () => {});
    fail(new Error('保存快照失败'), {}, '刷新');
    assert.equal(banner.hidden, false);
    assert.equal(banner.textContent, '刷新失败：保存快照失败');

    const row = ['运营', '1', 'A', 'SKU-A', ...Array(9).fill(0), 200, 40];
    const state = {generation: {shared_revision: 'old'}, sheets: {'日常补货': {rows: [row]}}};
    let loads = 0;
    const apply = build(state, async () => { loads++; }, () => {}, () => {}, () => {}, () => {});

    // Matching SKU/store is insufficient when the inventory basis has changed.
    await apply({generation: {shared_revision: 'new'}, quantity_updates: []});
    assert.equal(loads, 1);
    assert.equal(state.generation.shared_revision, 'old');

    const result = {generation: {shared_revision: 'old'}, snapshot: {client_cache_key: 'new-personal'},
        quantity_updates: [{index: 0, sku: 'SKU-A', store: '1', quantity: 600, after_days: 80, comment: 'personal'}],
        low_margin_sheet: {columns: ['SKU'], rows: [['SKU-A']]}};
    await apply(result);
    assert.equal(loads, 1);
    assert.equal(row[13], 600);
    assert.equal(row[14], 80);
    assert.equal(state.snapshotVersion, 'new-personal');
    assert.equal(state.sheets['日常补货'].comments['0']['13'], 'personal');
    assert.deepEqual(state.sheets['低毛利率'], result.low_margin_sheet);
    console.log('PASS: shared version changes reload the basis; same-version parameter changes update personal results');
}
run().catch(error => { console.error(error); process.exitCode = 1; });
