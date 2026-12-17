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
        assert.ok(!full.includes('id="dashboardIntro"'), 'The authorized fragment must not replay the intro');
        for (const scenario of ['first-open', 'slow-bootstrap', 'retry', 'expired-login', 'reduced-motion', 'missing-logo', 'skip', 'return-desktop', 'return-mobile']) {
            const returning = scenario.startsWith('return-');
            let releaseBootstrap;
            const holdBootstrap = new Promise(resolve => { releaseBootstrap = resolve; });
            const page = await browser.newPage({
                viewport: scenario === 'return-mobile' ? {width: 390, height: 844} : {width: 1916, height: 908},
                reducedMotion: scenario === 'reduced-motion' ? 'reduce' : 'no-preference',
            });
            if (returning) await page.addInitScript(() => sessionStorage.setItem('tc:dashboard-intro', '1'));
            let attempts = 0;
            let documents = 0;
            let logos = 0;
            const errors = [];
            page.on('pageerror', error => errors.push(error.message));
            page.on('request', request => { if (request.resourceType() === 'document') documents++; });
            await page.route('http://entry-qa.test/**', async route => {
                const url = new URL(route.request().url());
                if (url.pathname === '/dashboard') return route.fulfill({body: pending, contentType: 'text/html'});
                if (url.pathname === '/api/dashboard/bootstrap') {
                    attempts++;
                    if (returning) await holdBootstrap;
                    if (scenario === 'expired-login') return route.fulfill({status: 401, json: {auth_url: '/feishu/auth'}});
                    if (scenario === 'retry' && attempts === 1) return route.fulfill({status: 503, body: 'unavailable'});
                    if (scenario === 'slow-bootstrap') await new Promise(resolve => setTimeout(resolve, 3800));
                    return route.fulfill({json: {success: true, html: full.replace('<main class="dashboard-content" id="dashboard-overview">', '<main class="dashboard-content" id="dashboard-overview"><script>window.inertResponseExecuted=true</script>')}});
                }
                if (url.pathname === '/api/dashboard/favorites/state') return route.fulfill({json: {success: true, state: {dashboard_favorites: [], dashboard_favorite_items: [], dashboard_hidden_default_favorites: []}}});
                if (url.pathname.startsWith('/static/')) {
                    if (url.pathname.endsWith('/connection-logo-motion.svg')) {
                        logos++;
                        if (scenario === 'missing-logo') return route.fulfill({status: 404, body: ''});
                    }
                    if (scenario === 'slow-bootstrap' && url.pathname.endsWith('/all.min.css')) await new Promise(resolve => setTimeout(resolve, 3000));
                    const file = path.join(root, decodeURIComponent(url.pathname));
                    const contentType = file.endsWith('.js') ? 'application/javascript' : file.endsWith('.css') ? 'text/css' : file.endsWith('.svg') ? 'image/svg+xml' : 'application/octet-stream';
                    return route.fulfill({path: file, contentType});
                }
                return route.fulfill({status: 404, body: ''});
            });
            const started = Date.now();
            await page.goto('http://entry-qa.test/dashboard', {waitUntil: 'domcontentloaded'});
            if (scenario === 'slow-bootstrap') await page.locator('.dashboard-loading').waitFor({state: 'visible', timeout: 800});
            const shellMs = Date.now() - started;
            assert.ok(shellMs < 800, `Shell blocked by data or icon CSS: ${shellMs}ms`);
            const intro = page.locator('#dashboardIntro[open]');
            const cards = page.locator('.workspace-card:not(.dashboard-placeholder)');
            if (scenario === 'skip') {
                await intro.waitFor();
                await page.keyboard.press('Escape');
            }
            if (!['first-open', 'slow-bootstrap'].includes(scenario)) {
                await intro.waitFor({state: 'hidden', timeout: 1200});
            }
            assert.equal(await page.locator('.side-nav').evaluate(el => getComputedStyle(el).position), 'fixed');
            const brand = await page.locator('.brand-wrap').boundingBox();
            const brandImage = () => page.locator('.brand-wrap .brand').evaluate(el => getComputedStyle(el).backgroundImage);
            const geometry = () => page.evaluate(() => ['.side-nav .active', '.workspace-title', '.workspace-card'].map(selector => {
                const {x, y, width, height} = document.querySelector(selector).getBoundingClientRect();
                return {x, y, width, height};
            }));
            let shellGeometry;
            if (returning) {
                // The mobile drawer starts closed, but the loading shell keeps the same selection.
                assert.equal(await page.locator('.side-nav .active').textContent(), '我的收藏');
                assert.equal(await page.locator('.side-nav [data-department]').count(), 0);
                assert.equal(await page.locator('.right-tools').isVisible(), false);
                shellGeometry = await geometry();
                releaseBootstrap();
            }
            if (scenario === 'expired-login') {
                await page.getByRole('link', {name: '飞书登录', exact: true}).last().waitFor();
                assert.equal(await page.locator('.workspace-card:not(.dashboard-placeholder)').count(), 0);
            } else {
                if (scenario === 'slow-bootstrap') {
                    await intro.locator('.intro-status').waitFor({timeout: 3400});
                    assert.equal(await cards.count(), 0);
                    assert.equal(await page.locator('.dashboard-loading').getAttribute('aria-busy'), 'true');
                } else if (scenario === 'retry') {
                    await page.getByRole('button', {name: '重新加载', exact: true}).click();
                }
                await cards.first().waitFor({state: 'visible', timeout: 5000});
                if (returning) {
                    assert.deepEqual(await geometry(), shellGeometry, 'Navigation, title and first card must stay in place');
                    assert.ok(await page.locator('.right-tools').isVisible());
                }
                if (scenario === 'first-open') {
                    assert.ok(await intro.isVisible(), 'Workspace must render during playback');
                    assert.equal(await brandImage(), 'none', 'Do not play the header animation behind the intro');
                    await page.waitForFunction(() => document.querySelector('#dashboardIntro img').naturalWidth > 0);
                    await intro.waitFor({state: 'hidden', timeout: 3800});
                    assert.ok(Date.now() - started >= 2610, 'Let the SVG finish before revealing the workspace');
                }
                await intro.waitFor({state: 'hidden', timeout: 1200});
                assert.equal(await page.locator('.dashboard-loading').count(), 0);
                assert.equal(await page.locator('.workspace').count(), 1);
                assert.equal(await page.evaluate(() => window.inertResponseExecuted), undefined);
                assert.deepEqual(await page.locator('.brand-wrap').boundingBox(), brand);
                const logoFile = scenario === 'reduced-motion' ? 'ai-brain-chip-transparent.svg' : 'ai-brain-chip-motion-transparent.svg';
                assert.ok((await brandImage()).includes('/static/branding/' + logoFile), scenario);
                assert.equal(await page.locator('.side-nav').evaluate(el => getComputedStyle(el).position), 'fixed');
                if (scenario === 'return-mobile') {
                    assert.equal(await page.locator('.side-nav').isVisible(), false);
                    await page.getByRole('button', {name: '展开导航'}).click();
                }
                await page.locator('[data-group="operations"]').click();
                if (scenario === 'return-mobile') assert.equal(await page.locator('.side-nav').isVisible(), false);
                await page.locator('.workspace-card:not(.locked) .favorite-toggle').first().click();
                await page.setViewportSize({width: 390, height: 844});
                assert.ok(await page.locator('.workspace-card').first().isVisible());
            }
            assert.equal(documents, 1, 'Entry must hydrate without another document navigation');
            assert.equal(attempts, scenario === 'retry' ? 2 : 1);
            assert.equal(logos, returning || scenario === 'reduced-motion' ? 0 : 1);
            if (scenario === 'first-open') {
                await page.reload({waitUntil: 'domcontentloaded'});
                await cards.first().waitFor();
                assert.equal(await intro.count(), 0);
                assert.equal(logos, 1, 'Reload in the same tab must not request the animation again');
                assert.equal(attempts, 2, 'Permissions must still be loaded on reload');
            }
            assert.deepEqual(errors, []);
            results.push({scenario, shellMs, completedMs: Date.now() - started, attempts, documents, result: 'PASS'});
            await page.close();
        }
        console.log(JSON.stringify(results));
    } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
