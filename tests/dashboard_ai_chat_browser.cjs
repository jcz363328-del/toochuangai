// Run against the local dashboard. Intercept all Spark traffic before it leaves the browser.
const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');

(async () => {
    const browser = await chromium.launch({headless: true, executablePath: process.env.BROWSER_EXECUTABLE});
    try {
        const origin = 'http://127.0.0.1:8000';
        const page = await browser.newPage({viewport: {width: 1440, height: 880}});
        page.setDefaultTimeout(6000);
        const errors = [];
        const unexpected = [];
        const turns = [];
        page.on('pageerror', error => errors.push(error.message));
        await page.addInitScript(() => {
            sessionStorage.setItem('tc:dashboard-intro', '1');
            Object.defineProperty(navigator, 'clipboard', {value: {
                writeText: async text => { window.copiedReply = text; }
            }});
        });
        let inChat = false;
        await page.route('**/*', route => {
            const req = route.request();
            const url = new URL(req.url());
            if (url.origin === origin && url.pathname.startsWith('/api/dashboard/ai-chat')) {
                assert.ok(req.headers()['x-chat-identity']);
                if (url.pathname.endsWith('/status')) return route.fulfill({json: {available: true}});
                const {messages} = req.postDataJSON();
                turns.push(messages);
                const text = messages.at(-1).content;
                if (text.includes('转化率')) return new Promise(resolve => setTimeout(resolve, 700)).then(() => route.abort());
                if (text === '限流测试') return route.fulfill({status: 429, json: {message: '模型正忙，请稍后重试。'}});
                const answer = text.includes('Python') ? '```python\ndef unique_skus(ids):\n    return ids\n```'
                    : text.includes('翻译') ? 'Here is your replacement.' : '收到文本 **内容** <img src=x>';
                return route.fulfill({contentType: 'text/event-stream',
                    body: 'data: ' + JSON.stringify({content: answer}) + '\n\ndata: [DONE]\n\n'});
            }
            if (inChat && (url.origin !== origin || req.method() !== 'GET' ||
                !['/dashboard/ai-chat', '/dashboard'].includes(url.pathname) && !url.pathname.startsWith('/static/'))) {
                unexpected.push(url.pathname);
                return route.abort();
            }
            if (url.pathname === '/api/dashboard/favorites/state') {
                return route.fulfill({json: {success: true, state: {}}});
            }
            return req.method() === 'GET' && url.origin === origin ? route.continue() : route.abort();
        });
        await page.goto(origin + '/dashboard', {waitUntil: 'networkidle'});
        const link = page.getByRole('link', {name: '图创AI', exact: true});
        await link.waitFor();
        const bounds = await link.boundingBox();
        const avatar = await page.locator('.user-avatar').boundingBox();
        assert.ok(bounds.x + bounds.width <= avatar.x && Math.abs(bounds.y - avatar.y) < 2);
        await page.setViewportSize({width: 320, height: 740});
        const search = await page.locator('.search-wrap').boundingBox();
        const mobileLink = await link.boundingBox();
        assert.ok(mobileLink.x >= search.x + search.width && mobileLink.x + mobileLink.width <= 320);
        inChat = true;
        await link.click();
        await page.waitForURL('**/dashboard/ai-chat');
        const input = page.getByRole('textbox', {name: '输入消息'});
        const button = name => page.getByRole('button', {name, exact: true});
        await input.waitFor();
        await page.locator('#connection[data-state="ready"]').waitFor();
        await page.getByText('NVIDIA DGX Spark', {exact: true}).waitFor();
        await page.locator('.welcome-plane').waitFor();
        await page.emulateMedia({reducedMotion: 'reduce'});
        assert.equal(await page.locator('#welcome').evaluate(el => el.getAnimations({subtree: true}).length), 0);
        await page.emulateMedia({reducedMotion: 'no-preference'});
        for (const width of [1440, 320]) {
            await page.setViewportSize({width, height: 740});
            const welcome = await page.locator('#welcome').boundingBox();
            const composer = await page.locator('#composer').boundingBox();
            assert.ok(welcome.y + welcome.height < composer.y);
            assert.ok(composer.y + composer.height <= 740);
            assert.ok(await page.locator('#welcome').evaluate(el => el.scrollWidth <= el.clientWidth));
        }
        await page.locator('#notice').click();
        await page.getByText('对话与数据安全').waitFor();
        await page.keyboard.press('Escape');
        assert.ok(await button('发送').isDisabled());
        await button('数据分析').click();
        assert.match(await input.inputValue(), /转化率/);
        await input.press('Shift+Enter');
        assert.ok((await input.inputValue()).endsWith('\n'));
        await input.dispatchEvent('keydown', {key: 'Enter', isComposing: true});
        assert.equal(await page.locator('.user').count(), 0);
        await Promise.all([page.waitForRequest('**/api/dashboard/ai-chat'), input.press('Enter')]);
        await button('停止生成').click();
        await page.getByText('已停止生成', {exact: false}).waitFor();
        await input.fill('保留这条草稿');
        await button('展开侧栏').click();
        await button('新建对话').click();
        await page.setViewportSize({width: 1366, height: 850});
        await page.emulateMedia({reducedMotion: 'reduce'});
        await button('提示词库').click();
        await page.locator('#query').fill('翻译');
        await page.locator('#query').press('Enter');
        await button('发送').click();
        await page.getByText('your replacement', {exact: false}).waitFor();
        await button('复制回复').click();
        assert.match(await page.evaluate(() => window.copiedReply), /your replacement/);
        await page.keyboard.press('Control+k');
        await page.locator('#query').fill('转化率');
        await page.locator('#query').press('Enter');
        assert.equal(await input.inputValue(), '保留这条草稿');
        await input.fill('');
        const content = '<img src=x onerror=alert(1)> & 本地文件';
        await page.locator('#textFile').setInputFiles({name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from(content)});
        await page.waitForFunction(text => document.querySelector('textarea').value === text, content);
        await input.press('Enter');
        await page.locator('.assistant strong').waitFor();
        assert.equal(await page.locator('.assistant img:not(.author img)').count(), 0);
        assert.deepEqual(turns.at(-1), [{role: 'user', content}]);
        assert.equal(await page.locator('.user img').count(), 0);
        assert.equal(await page.locator('.user').last().textContent(), content);
        await input.fill('限流测试');
        await input.press('Enter');
        await page.getByText('模型正忙，请稍后重试。').waitFor();
        assert.equal(await input.inputValue(), '限流测试');
        assert.deepEqual(turns.at(-1).map(item => item.role), ['user', 'assistant', 'user']);
        await page.locator('.thread.selected .square').click();
        await page.locator('#threadTitle').fill('改名测试');
        await button('保存').click();
        await page.reload();
        assert.equal(await page.locator('#currentTitle').textContent(), '改名测试');
        assert.equal(await page.locator('.thread').count(), 2);
        for (const width of [1440, 1024, 801, 768, 390, 320]) {
            await page.setViewportSize({width, height: 740});
            assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth &&
                document.querySelector('#send').getBoundingClientRect().right <= innerWidth));
        }
        await button('展开侧栏').click();
        await page.locator('.thread.selected .square').click();
        await button('删除对话').click();
        await button('确认删除').click();
        await page.locator('#welcome').waitFor();
        assert.equal(await page.locator('.thread').count(), 1);
        await button('编写代码').click();
        await button('发送').click();
        assert.match(await page.locator('pre code').textContent(), /def unique_skus/);
        assert.ok(await page.evaluate(() => document.querySelector('#conversation').scrollWidth <= innerWidth));

        // Pause an SSE response inside the table divider, bold span and HTML break.
        await page.evaluate(() => {
            const originalFetch = window.fetch;
            window.fetch = async (url, options) => {
                if (url !== '/api/dashboard/ai-chat' || options.method !== 'POST') return originalFetch(url, options);
                window.fetch = originalFetch;
                const stream = new ReadableStream({
                    start(controller) {
                        window.feed = content => {
                            const chunk = content === null ? '[DONE]' : JSON.stringify({content});
                            controller.enqueue(new TextEncoder().encode('data: ' + chunk + '\n\n'));
                            if (content === null) controller.close();
                        };
                    }
                });
                return new Response(stream, {headers: {'Content-Type': 'text/event-stream'}});
            };
        });
        await input.fill('展示工作示例');
        await input.press('Enter');
        await page.waitForFunction(() => typeof window.feed === 'function');
        const feed = chunk => page.evaluate(value => window.feed(value), chunk);
        const answer = page.locator('.assistant .answer').last();
        await feed('常用功能\n\n| 类别 | 具体工作示例 |\n|----');
        await answer.getByText('常用功能', {exact: true}).waitFor();
        assert.equal(await answer.innerText(), '常用功能');
        await feed('|:---|\n| **文字写作');
        await answer.locator('td').first().getByText('文字写作', {exact: true}).waitFor();
        await feed('** | 润色<b');
        await answer.locator('td strong').waitFor();
        assert.doesNotMatch(await answer.innerText(), /\*\*|<b|\|/);
        await feed('r>报告<BR />校对 |\n| **翻译** | 中译英 |\n');
        await answer.locator('tbody tr').nth(1).waitFor();
        assert.equal(await answer.locator('td br').count(), 2);
        await feed(null);
        await page.locator('.generating').waitFor({state: 'detached'});
        assert.equal(await answer.locator('th').count(), 2);
        assert.equal(await answer.locator('td strong').count(), 2);
        await button('复制回复').last().click();
        const copiedTable = await page.evaluate(() => window.copiedReply);
        assert.match(copiedTable, /润色\n报告\n校对/);
        assert.doesNotMatch(copiedTable, /\*\*|<br|\|/i);
        await page.reload();
        await answer.locator('table').waitFor();
        assert.equal(await answer.locator('td br').count(), 2);
        assert.ok(await page.evaluate(() => document.querySelector('#conversation').scrollWidth <= innerWidth));
        const literal = '| **保留原文** | <br> |';
        await page.route('**/api/dashboard/ai-chat', route => route.fulfill({
            contentType: 'text/event-stream',
            body: 'data: ' + JSON.stringify({content: [
                '### 格式测试', '- 第一项', '- 第二项', '', '行内 `<br>`',
                '', '```html', literal, '```', '', '![图片](https://example.invalid/image)'
            ].join('\n')}) + '\n\ndata: [DONE]\n\n'
        }));
        await input.fill('格式测试');
        await input.press('Enter');
        await answer.locator('h4').waitFor();
        assert.equal(await answer.locator('li').count(), 2);
        assert.equal(await answer.locator('p code').textContent(), '<br>');
        assert.equal(await answer.locator('pre code').textContent(), literal);
        assert.equal(await answer.locator('img,br,table').count(), 0);
        assert.deepEqual(unexpected, []);
        inChat = false;
        await page.getByRole('link', {name: '返回工作台'}).click();
        await page.waitForURL('**/dashboard');
        await link.waitFor();
        assert.deepEqual(errors, []);
        console.log('Dashboard chat passed: entry, Spark status, privacy, streaming Markdown, copy, cancel, 429, multi-turn context, history, text import and return.');
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
