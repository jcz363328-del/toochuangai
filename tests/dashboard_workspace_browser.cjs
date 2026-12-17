// Run against a local dashboard. Keep all test edits and menu clicks off the server.
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

(async () => {
    const output = path.resolve(__dirname, '../outputs/workspace-refresh');
    fs.mkdirSync(output, { recursive: true });
    const browser = await chromium.launch({ executablePath: process.env.BROWSER_EXECUTABLE, headless: true });
    try {
        const context = await browser.newContext({ viewport: { width: 1440, height: 960 }, reducedMotion: 'reduce' });
        const page = await context.newPage();
        const errors = [];
        let catalogRequests = 0;
        page.on('pageerror', error => errors.push(error.message));
        page.on('request', request => { if (request.url().includes('/api/dashboard/workspace/catalog')) catalogRequests += 1; });
        const dashboard = 'http://127.0.0.1:8000/dashboard';
        await page.route('**/*', route => route.request().method() === 'GET' ? route.continue() : route.abort());
        await page.route('**/api/dashboard/favorites/state*', route => route.fulfill({json: {success: true, state: {}}}));
        await page.route('**/api/menu_click', route => route.fulfill({json: {success: true}}));
        await page.goto(dashboard, { waitUntil: 'domcontentloaded', timeout: 60000 });
        const ready = async () => {
            await page.waitForSelector('.workspace .workspace-card');
            await page.evaluate(() => window.dashboardFavoritesReady);
        };
        await ready();
        const catalog = await page.locator('#workspaceCatalog').evaluate(element => JSON.parse(element.textContent));
        assert.equal(catalog.success, true);
        const cards = page.locator('.workspace-card');
        const titles = () => cards.locator('strong').allTextContents();
        const click = name => page.getByRole('button', {name, exact: true}).click();
        assert.equal(await page.locator('.side-nav-item.active').getAttribute('data-group'), 'favorites');
        assert.equal(await page.locator('.app-summary').count(), await cards.count());
        assert.ok(await page.locator('.workspace-welcome').isVisible());
        assert.equal(await page.locator('.workspace-notice:visible').count(), 0);
        const before = await titles();
        await click('整理收藏');
        await cards.first().dragTo(cards.nth(1));
        assert.equal((await titles())[0], before[1]);
        await click('完成');
        await page.reload();
        await ready();
        assert.equal((await titles())[0], before[1]);
        await click('整理收藏');
        await cards.first().locator('.order-buttons button').last().click();
        assert.deepEqual(await titles(), before);
        await click('取消');
        assert.equal((await titles())[0], before[1]);
        await click('添加应用');
        const newCard = page.locator('.workspace-card[aria-pressed="false"]').first();
        const newName = await newCard.locator('strong').textContent();
        await newCard.click();
        await click('完成');
        assert.ok((await titles()).includes(newName));
        await cards.last().locator('.favorite-toggle').click();
        assert.equal(await cards.count(), before.length);
        await click('收起导航');
        assert.equal(await page.locator('.side-nav-item.active span').isVisible(), false);
        await click('展开导航');
        await click('部门应用');
        assert.equal(await page.locator('.department-list').isVisible(), false);
        await click('部门应用');
        await click('总览');
        const overviewSearch = page.locator('#featureSearch');
        await page.keyboard.press('Control+k');
        assert.ok(await overviewSearch.evaluate(input => document.activeElement === input));
        const permissionOrder = await page.locator('.workspace-card').evaluateAll(cards => cards.map(card => card.classList.contains('locked')));
        const firstLocked = permissionOrder.indexOf(true);
        if (firstLocked >= 0) {
            assert.ok(permissionOrder.slice(firstLocked).every(Boolean));
            assert.equal(await page.locator('.workspace-locked-divider').count(), 1);
            assert.equal(await page.locator('.workspace-locked-divider').evaluate(element => element.nextElementSibling.classList.contains('locked')), true);
        }
        const overviewTotal = await page.locator('.workspace-card:visible').count();
        await overviewSearch.fill('视频');
        assert.ok(await page.locator('.workspace-card:visible').count() > 0);
        assert.ok((await page.locator('.workspace-card:visible strong').allTextContents()).every(name => name.includes('视频')));
        assert.equal(await page.locator('#featureSearch').inputValue(), '视频');
        await overviewSearch.fill('不存在的功能_workspace_search_test');
        assert.equal(await page.locator('.workspace-card:visible').count(), 0);
        assert.equal(await page.locator('.workspace-status').isVisible(), true);
        if (firstLocked >= 0) assert.equal(await page.locator('.workspace-locked-divider').isVisible(), false);
        assert.equal(await page.locator('.workspace-total').textContent(), '0');
        await click('退出搜索');
        assert.equal(await page.locator('.workspace-card:visible').count(), overviewTotal);
        assert.equal(await page.locator('.workspace-status').isVisible(), false);
        await page.locator('#featureSearch').fill('gMv');
        assert.equal(await overviewSearch.inputValue(), 'gMv');
        assert.ok((await page.locator('.workspace-card:visible strong').allTextContents()).every(name => name.toLowerCase().includes('gmv')));
        await overviewSearch.press('Escape');
        assert.equal(await page.locator('#featureSearch').inputValue(), '');
        assert.equal(await page.locator('.workspace-card:visible').count(), overviewTotal);
        assert.equal(await page.locator('.side-nav-item[data-group="business"]').count(), 0);
        const innovationLink = page.locator('.side-nav a.side-nav-item').filter({ hasText: '创新提案管理' });
        assert.equal(await innovationLink.count(), 1);
        assert.ok(await innovationLink.getAttribute('href'));
        assert.equal(await innovationLink.evaluate(element => element.previousElementSibling.dataset.group), 'favorites');
        const sidebar = await page.locator('.side-nav').evaluate(element => ({ left: element.getBoundingClientRect().left, position: getComputedStyle(element).position }));
        assert.equal(sidebar.left, 0);
        assert.equal(sidebar.position, 'fixed');
        for (const width of [2207, 1440, 768, 600, 390, 320]) {
            await page.setViewportSize({ width, height: 960 });
            if (width <= 760) await click('展开导航');
            await page.evaluate(() => window.scrollTo(0, 0));
            await page.waitForTimeout(120);
            const shell = await page.evaluate(() => {
                const header = document.querySelector('.topbar').getBoundingClientRect();
                const navigation = document.querySelector('.side-nav').getBoundingClientRect();
                const brand = document.querySelector('.brand-wrap').getBoundingClientRect();
                const title = document.querySelector('.workspace-title').getBoundingClientRect();
                return { headerTop: header.top, headerBottom: header.bottom, navigationTop: navigation.top, navigationRight: navigation.right, brandRight: brand.right, titleTop: title.top };
            });
            assert.equal(shell.headerTop, 0, `header at ${width}px`);
            assert.ok(Math.abs(shell.navigationTop - shell.headerBottom) <= 1, `navigation offset at ${width}px`);
            assert.ok(shell.brandRight <= shell.navigationRight + 1, `brand width at ${width}px`);
            assert.ok(shell.titleTop >= shell.headerBottom, `content offset at ${width}px`);
            assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `overflow at ${width}px`);
            if (width <= 760) await page.keyboard.press('Escape');
            await page.evaluate(() => window.scrollTo(0, 400));
            assert.equal(await page.locator('.topbar').evaluate(element => element.getBoundingClientRect().top), 0);
        }
        await page.setViewportSize({ width: 1440, height: 960 });
        await page.evaluate(() => window.scrollTo(0, 0));
        await page.waitForTimeout(120);
        await page.screenshot({ path: path.join(output, 'workspace-shell.png') });
        const groups = [];
        for (const group of catalog.groups) {
            assert.deepEqual(group.errors, []);
            await page.locator(`.side-nav-item[data-group="${group.key}"]`).click();
            assert.equal(await page.locator('.workspace-card:not(.locked) .app-summary').count(), group.items.filter(item => item.allowed !== false).length);
            assert.equal(await page.locator('.workspace-notice:visible').count(), 0);
            assert.equal(await page.locator('.workspace-card').count(), group.items.length, group.key);
            assert.equal(await page.locator('.workspace-card.locked').count(), group.items.filter(item => item.allowed === false).length, group.key);
            const ordered = await page.locator('.workspace-card').evaluateAll(cards => cards.map(card => card.classList.contains('locked')));
            const start = ordered.indexOf(true);
            if (start >= 0) assert.ok(ordered.slice(start).every(Boolean), `locked features must be last in ${group.key}`);
            groups.push({ key: group.key, name: group.name, total: group.items.length, available: group.items.filter(item => item.allowed).length, features: group.items.map(item => ({ name: item.menu, href: item.href, allowed: item.allowed, required_permissions: item.required_permissions })) });
            if (['tk_project_group', 'ai_dept'].includes(group.key)) await page.screenshot({ path: path.join(output, `${group.key}.png`), fullPage: true });
        }
        const hasAi = catalog.groups.some(group => group.key === 'ai_dept');
        if (!hasAi) {
            assert.equal(await page.locator('.side-nav-item[data-group="ai_dept"]').count(), 0);
            assert.equal((await context.request.get('http://127.0.0.1:8000/ai_modules')).status(), 403);
        }
        await page.locator(`.side-nav-item[data-group="${hasAi ? 'ai_dept' : 'operations'}"]`).click();
        const locked = page.locator('.workspace-card.locked').first();
        if (await locked.count()) {
            await Promise.all([
                page.waitForEvent('dialog').then(dialog => dialog.dismiss()),
                locked.click({ force: true })
            ]);
        }
        await page.locator('.side-nav-item[data-group="tk_project_group"]').click();
        await page.locator('#featureSearch').fill('视频');
        assert.ok(await page.locator('.workspace-card:visible').count() > 0);
        await page.locator('#featureSearch').fill('');
        await page.locator('.side-nav-item[data-group="favorites"]').click();
        assert.equal(await page.locator('.workspace-card').count(), await page.locator('.workspace-card:not(.locked)').count());
        const privateItem = { menu: 'AI private test', href: '/__workspace_ai_test__', id: 'ai-private-test', allowed: true, iconClass: 'fas fa-robot' };
        const simulated = { ...catalog, can_access_ai_workspace: true, groups: catalog.groups.filter(group => group.key !== 'ai_dept').concat({ key: 'ai_dept', name: 'AI部', items: [privateItem], errors: [] }) };
        await page.route('**/api/dashboard/bootstrap', async route => {
            const response = await route.fetch();
            const data = await response.json();
            data.html = data.html.replace(/<script id="workspaceCatalog" type="application\/json">[\s\S]*?<\/script>/, `<script id="workspaceCatalog" type="application/json">${JSON.stringify(simulated).replace(/</g, '\\u003c')}</script>`);
            await route.fulfill({ response, json: data });
        }, { times: 2 });
        await page.goto(dashboard, { waitUntil: 'domcontentloaded', timeout: 60000 });
        await page.waitForSelector('.side-nav-item[data-group="ai_dept"]');
        assert.equal(await page.locator('.workspace-card').filter({ hasText: privateItem.menu }).count(), 0);
        await page.locator('.side-nav-item[data-group="ai_dept"]').click();
        assert.equal(await page.locator('.workspace-card').filter({ hasText: privateItem.menu }).count(), 1);
        await page.locator('.side-nav-item[data-group="overview"]').click();
        assert.equal(await page.locator('.workspace-card').filter({ hasText: privateItem.menu }).count(), 0);
        await page.route('**/__workspace_ai_test__', route => route.fulfill({body: 'Test application'}));
        await overviewSearch.fill(privateItem.menu);
        await overviewSearch.press('Enter');
        await page.waitForURL('**/__workspace_ai_test__');
        await page.goto(dashboard);
        await ready();
        assert.equal(await page.locator('.recent-item strong').first().textContent(), privateItem.menu);
        await click('查看全部');
        assert.deepEqual(await titles(), [privateItem.menu]);
        // The feature is no longer in the permission-scoped catalog on the third visit.
        await page.goto(dashboard);
        await ready();
        await click('最近使用');
        assert.equal(await cards.count(), 0);

        // Check a full rotation, starting five minutes before midnight in Beijing.
        await page.clock.install({ time: new Date('2026-12-17T15:55:00Z') });
        await page.goto(dashboard);
        await ready();
        const quote = page.locator('#workspaceQuote');
        const firstQuote = '再小的想法，也值得一次试飞。';
        assert.equal(await quote.textContent(), firstQuote);
        await page.reload();
        await ready();
        assert.equal(await quote.textContent(), firstQuote);
        await page.clock.fastForward(5 * 60_000);
        assert.equal(await quote.textContent(), '把重复交给 AI，把创造留给自己。');
        const seen = new Set([firstQuote, await quote.textContent()]);
        for (let day = 2; day < 6; day++) {
            await page.clock.fastForward(86_400_000);
            seen.add(await quote.textContent());
        }
        assert.equal(seen.size, 6);
        assert.equal(await quote.locator('em').textContent(), '创新机会');
        await page.setViewportSize({ width: 320, height: 760 });
        await page.evaluate(() => document.fonts.ready);
        assert.ok(await quote.evaluate(element => element.scrollWidth <= element.clientWidth &&
            element.getBoundingClientRect().bottom <= element.closest('.workspace-welcome').getBoundingClientRect().bottom));
        await page.clock.fastForward(86_400_000);
        assert.equal(await quote.textContent(), firstQuote);

        assert.equal(catalogRequests, 0, 'Department switching must not fetch the catalog again');
        assert.deepEqual(errors, []);
        const report = { groups, javascript_errors: errors, additional_catalog_requests: catalogRequests, result: 'passed' };
        fs.writeFileSync(path.join(output, 'audit.json'), JSON.stringify(report, null, 2));
        console.log(JSON.stringify({ ...report, groups: groups.map(({ features, ...group }) => group) }, null, 2));
        await context.close();
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
