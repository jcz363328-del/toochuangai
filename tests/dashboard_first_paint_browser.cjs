// Usage: node tests/dashboard_first_paint_browser.cjs <rendered dashboard HTML>
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

(async () => {
    const html = fs.readFileSync(process.argv[2], 'utf8');
    const root = path.resolve(__dirname, '..');
    const browser = await chromium.launch({headless: true,
        ...(process.env.BROWSER_EXECUTABLE ? {executablePath: process.env.BROWSER_EXECUTABLE} : {})});
    const results = [];
    try {
        for (const scenario of ['slow-sync', 'edit-during-sync', 'offline']) {
            const page = await browser.newPage({viewport: {width: 1440, height: 900}});
            const errors = [];
            page.on('pageerror', error => errors.push(error.message));
            let syncCompleted = false;
            let server = {dashboard_favorites: [], dashboard_favorite_items: [], dashboard_hidden_default_favorites: []};
            await page.route('http://home-qa.test/**', async route => {
                const url = new URL(route.request().url());
                if (url.pathname === '/dashboard') return route.fulfill({body: html, contentType: 'text/html'});
                if (url.pathname === '/api/dashboard/favorites/state') {
                    if (scenario === 'offline') return route.abort('failed');
                    if (route.request().method() === 'PATCH') {
                        const change = route.request().postDataJSON();
                        const key = item => typeof item === 'string' ? item : `${item.menu}::${item.href}`;
                        const values = new Map(server[change.bucket].map(item => [key(item), item]));
                        for (const id of change.remove || []) values.delete(id);
                        for (const item of change.add || change.bootstrap || []) values.set(key(item), item);
                        server[change.bucket] = [...values.values()];
                        return route.fulfill({json: {success: true, state: server}});
                    }
                    const snapshot = JSON.parse(JSON.stringify(server));
                    await new Promise(resolve => setTimeout(resolve, 2000));
                    syncCompleted = true;
                    return route.fulfill({json: {success: true, state: snapshot}});
                }
                if (url.pathname.startsWith('/static/')) {
                    const file = path.join(root, decodeURIComponent(url.pathname));
                    const contentType = file.endsWith('.js') ? 'application/javascript' : file.endsWith('.css') ? 'text/css' : 'application/octet-stream';
                    return route.fulfill({path: file, contentType});
                }
                return route.fulfill({status: 404, body: ''});
            });
            const started = Date.now();
            await page.goto('http://home-qa.test/dashboard', {waitUntil: 'domcontentloaded'});
            await page.locator('.workspace-card').first().waitFor({state: 'visible', timeout: 1500});
            const firstPaintMs = Date.now() - started;
            assert.ok(firstPaintMs < 1500, `First paint blocked: ${firstPaintMs}ms`);
            if (scenario !== 'offline') assert.equal(syncCompleted, false, 'Cards should appear before synchronization');
            if (scenario === 'edit-during-sync') {
                const target = await page.locator('#workspaceCatalog').evaluate(element => {
                    const catalog = JSON.parse(element.textContent);
                    const group = catalog.groups.find(item => item.key === 'ai_dept' && item.items.some(feature => feature.allowed !== false)) ||
                        catalog.groups.find(item => item.items.some(feature => feature.allowed !== false));
                    return {...group.items.find(item => item.allowed !== false), group: group.key};
                });
                await page.locator(`[data-group="${target.group}"]`).click();
                const card = page.locator('.workspace-card').filter({has: page.locator('strong').filter({hasText: target.menu})}).first();
                await card.locator('.favorite-toggle').click();
                await page.evaluate(() => window.dashboardFavoritesReady);
                const local = await page.evaluate(() => {
                    const catalog = JSON.parse(document.getElementById('workspaceCatalog').textContent);
                    return JSON.parse(localStorage.getItem(`dashboard_favorite_items:${catalog.user_key}`));
                });
                assert.ok(local.some(item => item.menu === target.menu), 'Slow GET undid a local edit');
                assert.ok(server.dashboard_favorite_items.some(item => item.menu === target.menu));
                assert.ok(await card.locator('.favorite-toggle').evaluate(button => button.classList.contains('active')));
                assert.equal(await page.locator('.side-nav-item.active').getAttribute('data-group'), target.group);
            } else {
                await page.evaluate(() => window.dashboardFavoritesReady);
                assert.ok(await page.locator('.workspace-card').count() > 0);
            }
            await page.setViewportSize({width: 390, height: 844});
            assert.ok(await page.locator('.workspace-card').first().isVisible());
            assert.deepEqual(errors, []);
            results.push({scenario, firstPaintMs, result: 'PASS'});
            await page.close();
        }
        console.log(JSON.stringify(results));
    } finally {
        await browser.close();
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
