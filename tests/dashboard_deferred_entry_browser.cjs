// Usage: node tests/dashboard_deferred_entry_browser.cjs <pending HTML> <authorized HTML>
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');

(async () => {
    const pending = fs.readFileSync(process.argv[2], 'utf8');
    const full = fs.readFileSync(process.argv[3], 'utf8');
    const root = path.resolve(__dirname, '..');
    const browser = await chromium.launch({headless: true,
        ...(process.env.BROWSER_EXECUTABLE ? {executablePath: process.env.BROWSER_EXECUTABLE} : {})});
    const results = [];
    try {
        for (const scenario of ['slow-bootstrap', 'retry', 'expired-login']) {
            const page = await browser.newPage({viewport: {width: 1440, height: 900}});
            let attempts = 0;
            let documents = 0;
            const errors = [];
            page.on('pageerror', error => errors.push(error.message));
            page.on('request', request => { if (request.resourceType() === 'document') documents++; });
            await page.route('http://entry-qa.test/**', async route => {
                const url = new URL(route.request().url());
                if (url.pathname === '/dashboard') return route.fulfill({body: pending, contentType: 'text/html'});
                if (url.pathname === '/api/dashboard/bootstrap') {
                    attempts++;
                    if (scenario === 'expired-login') return route.fulfill({status: 401, json: {auth_url: '/feishu/auth'}});
                    if (scenario === 'retry' && attempts === 1) return route.fulfill({status: 503, body: 'unavailable'});
                    if (scenario === 'slow-bootstrap') await new Promise(resolve => setTimeout(resolve, 3000));
                    return route.fulfill({json: {success: true, html: full.replace('<main class="dashboard-content" id="dashboard-overview">', '<main class="dashboard-content" id="dashboard-overview"><script>window.inertResponseExecuted=true</script>')}});
                }
                if (url.pathname === '/api/dashboard/favorites/state') return route.fulfill({json: {success: true, state: {dashboard_favorites: [], dashboard_favorite_items: [], dashboard_hidden_default_favorites: []}}});
                if (url.pathname.startsWith('/static/')) {
                    if (scenario === 'slow-bootstrap' && url.pathname.endsWith('/all.min.css')) await new Promise(resolve => setTimeout(resolve, 3000));
                    const file = path.join(root, decodeURIComponent(url.pathname));
                    const contentType = file.endsWith('.js') ? 'application/javascript' : file.endsWith('.css') ? 'text/css' : 'application/octet-stream';
                    return route.fulfill({path: file, contentType});
                }
                return route.fulfill({status: 404, body: ''});
            });
            const started = Date.now();
            await page.goto('http://entry-qa.test/dashboard', {waitUntil: 'domcontentloaded'});
            await page.locator('.dashboard-loading').waitFor({state: 'visible', timeout: 800});
            const shellMs = Date.now() - started;
            assert.ok(shellMs < 800, `Shell blocked by data or icon CSS: ${shellMs}ms`);
            assert.equal(await page.locator('.side-nav').evaluate(el => getComputedStyle(el).position), 'fixed');
            const brand = await page.locator('.brand-wrap').boundingBox();
            if (scenario === 'expired-login') {
                await page.getByRole('link', {name: '飞书登录', exact: true}).last().waitFor();
                assert.equal(await page.locator('.workspace-card:not(.dashboard-placeholder)').count(), 0);
            } else {
                if (scenario === 'slow-bootstrap') {
                    assert.equal(await page.locator('.workspace-card:not(.dashboard-placeholder)').count(), 0);
                    assert.equal(await page.locator('.dashboard-loading').getAttribute('aria-busy'), 'true');
                } else {
                    await page.getByRole('button', {name: '重新加载', exact: true}).click();
                }
                await page.locator('.workspace-card:not(.dashboard-placeholder)').first().waitFor({state: 'visible', timeout: 5000});
                assert.equal(await page.locator('.dashboard-loading').count(), 0);
                assert.equal(await page.locator('.workspace').count(), 1);
                assert.equal(await page.evaluate(() => window.inertResponseExecuted), undefined);
                assert.deepEqual(await page.locator('.brand-wrap').boundingBox(), brand);
                assert.equal(await page.locator('.side-nav').evaluate(el => getComputedStyle(el).position), 'fixed');
                await page.locator('[data-group="operations"]').click();
                await page.locator('.workspace-card:not(.locked) .favorite-toggle').first().click();
                await page.setViewportSize({width: 390, height: 844});
                assert.ok(await page.locator('.workspace-card').first().isVisible());
            }
            assert.equal(documents, 1, 'Entry must hydrate without another document navigation');
            assert.deepEqual(errors, []);
            results.push({scenario, shellMs, completedMs: Date.now() - started, attempts, documents, result: 'PASS'});
            await page.close();
        }
        console.log(JSON.stringify(results));
    } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
