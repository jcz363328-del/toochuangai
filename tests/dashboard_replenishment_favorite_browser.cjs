// Usage: node tests/dashboard_replenishment_favorite_browser.cjs <allowed.html> <denied.html>
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

(async () => {
    const browser = await chromium.launch({headless:true,
        ...(process.env.BROWSER_EXECUTABLE ? {executablePath:process.env.BROWSER_EXECUTABLE} : {})});
    const root = path.resolve(__dirname, '..');
    const menu = '智能补货中心';
    try {
        for (const scenario of ['new-user', 'legacy-favorite', 'slow-sync', 'dismissed', 'denied']) {
            const page = await browser.newPage();
            const errors = [];
            page.on('pageerror', error => errors.push(error.message));
            const state = {dashboard_favorites:[],dashboard_favorite_items:[],dashboard_hidden_default_favorites:[]};
            if (scenario === 'legacy-favorite') state.dashboard_favorite_items.push({
                id:'智能补货中心-亚马逊::/ai/daily-replenishment-operation',menu:'智能补货中心-亚马逊',
                href:'/ai/daily-replenishment-operation',permission:'daily_replenishment_operation'});
            if (scenario === 'dismissed') state.dashboard_hidden_default_favorites.push(menu);
            const html = fs.readFileSync(process.argv[scenario === 'denied' ? 3 : 2], 'utf8');
            let delay = scenario === 'slow-sync';
            await page.route('**/*', async route => {
                const url = new URL(route.request().url());
                if (url.pathname === '/dashboard') return route.fulfill({contentType:'text/html',body:html});
                if (url.pathname === '/api/dashboard/favorites/state') {
                    if (route.request().method() === 'PATCH') {
                        const change = route.request().postDataJSON();
                        const key = item => typeof item === 'string' ? item : `${item.menu}::${item.href}`;
                        const values = new Map(state[change.bucket].map(item => [key(item),item]));
                        for (const id of change.remove || []) values.delete(id);
                        for (const item of change.add || change.bootstrap || []) values.set(key(item),item);
                        state[change.bucket] = [...values.values()];
                        return route.fulfill({json:{success:true,state}});
                    }
                    const snapshot = JSON.parse(JSON.stringify(state));
                    if (delay) { delay=false; await new Promise(resolve => setTimeout(resolve,2000)); }
                    return route.fulfill({json:{success:true,state:snapshot}});
                }
                if (url.pathname.startsWith('/static/')) return route.fulfill({path:path.join(root,decodeURIComponent(url.pathname))});
                return route.fulfill({status:404,body:''});
            });
            const card = () => page.locator('.workspace-card').filter({has:page.locator('strong').filter({hasText:new RegExp(`^${menu}$`)})});
            await page.goto('http://favorites.test/dashboard', {waitUntil:'domcontentloaded'});
            if (scenario === 'denied') {
                await page.evaluate(() => window.dashboardFavoritesReady);
                assert.equal(await card().count(),0);
                await page.locator('[data-group="operations"]').click();
                assert.ok(await card().evaluate(element => element.classList.contains('locked')));
                assert.equal(await card().locator('.favorite-toggle').count(),0);
            } else {
                if (scenario !== 'dismissed') {
                    await card().waitFor({state:'visible'});
                    assert.equal(await card().count(),1);
                    assert.ok(await card().locator('.favorite-toggle').evaluate(button => button.classList.contains('active')));
                    if (scenario !== 'slow-sync') await page.evaluate(() => window.dashboardFavoritesReady);
                    await card().locator('.favorite-toggle').click();
                    await page.evaluate(() => window.dashboardFavoritesReady);
                    assert.equal(await card().count(),0);
                    assert.ok(state.dashboard_hidden_default_favorites.includes(menu));
                    await page.reload();
                }
                await page.evaluate(() => window.dashboardFavoritesReady);
                assert.equal(await card().count(),0);
                await page.locator('[data-group="operations"]').click();
                assert.ok(!(await card().locator('.favorite-toggle').evaluate(button => button.classList.contains('active'))));
                await card().locator('.favorite-toggle').click();
                await page.locator('[data-group="favorites"]').click();
                assert.equal(await card().count(),1);
                assert.ok(await card().locator('.favorite-toggle').evaluate(button => button.classList.contains('active')));
                assert.equal(await page.locator('.workspace-card strong').filter({hasText:'智能补货中心-亚马逊'}).count(),0);
            }
            assert.deepEqual(errors,[]);
            console.log(`PASS: ${scenario}`);
            await page.close();
        }
    } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode=1; });
