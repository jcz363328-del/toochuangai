const { chromium } = require('C:/Users/admin/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const rendered = spawnSync('python', ['-c', `
import json
from pathlib import Path
from flask import Flask, render_template
app = Flask(__name__, template_folder=str(Path('templates').resolve()))
app.add_url_rule('/', endpoint='dashboard', view_func=lambda: '')
with app.test_request_context():
    print(json.dumps({str(mode): render_template('流程与AI部/developer_product_sales.html',
        developer='杨悦' if mode else '普通开发人', can_select_developer=mode,
        default_start='2026-11-05', default_end='2026-12-04') for mode in (True, False)}))
`], { cwd: root, encoding: 'utf8', env: { ...process.env, PYTHONIOENCODING: 'utf-8' } });
assert.equal(rendered.status, 0, rendered.stderr);
const html = JSON.parse(rendered.stdout);

(async () => {
    const browser = await chromium.launch({ executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', headless: true });
    const output = path.join(root, 'outputs/developer-product-sales');
    fs.mkdirSync(output, { recursive: true });
    try {
        const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
        const errors = [], queries = [];
        let failOptions = false;
        let dailyRows = [{ date: '2026-11-05', sales: 1200, profit: 240, margin: 0.2 }];
        page.on('pageerror', error => errors.push(error.message));
        await page.route('https://sales.test/**', async route => {
            const url = new URL(route.request().url());
            if (url.pathname === '/selector' || url.pathname === '/ordinary') {
                return route.fulfill({ contentType: 'text/html', body: html[url.pathname === '/selector' ? 'True' : 'False'] });
            }
            if (url.pathname.endsWith('/options')) {
                if (failOptions) {
                    failOptions = false;
                    return route.fulfill({ status: 503, json: { success: false, message: '开发人及店铺加载失败，请稍后重试' } });
                }
                const developer = url.searchParams.get('developer') || '';
                const stores = developer === '开发人甲' ? [{ store: 37, name: '示例一店' }, { store: 82, name: '示例二店' }]
                    : developer === '开发人乙' ? [{ store: 90, name: '示例三店' }] : [];
                return route.fulfill({ json: { success: true, developers: ['开发人甲', '开发人乙', '未匹配'], developer, stores } });
            }
            if (url.pathname === '/api/ai/developer-product-sales') {
                queries.push(Object.fromEntries(url.searchParams));
                const sales = dailyRows.reduce((total, row) => total + row.sales, 0);
                const profit = dailyRows.reduce((total, row) => total + row.profit, 0);
                return route.fulfill({ json: { success: true, data: {
                    developer: url.searchParams.get('developer') || '普通开发人', store: Number(url.searchParams.get('store')),
                    sales, profit, margin: sales ? profit / sales : null, cumulative_start: '2024-06-01',
                    cumulative_sales: 650000, progress: 1.3,
                    daily: dailyRows,
                } } });
            }
            return route.abort();
        });

        await page.goto('https://sales.test/selector');
        await page.waitForFunction(() => !document.getElementById('developer').disabled);
        assert.equal(await page.locator('#run').isDisabled(), true);
        await page.selectOption('#developer', '开发人甲');
        await page.waitForFunction(() => document.getElementById('store').value === '37');
        assert.equal(await page.locator('#store option').count(), 2);
        await page.click('#run');
        await page.waitForFunction(() => document.getElementById('sales').textContent === '1,200.00');
        assert.equal(queries.at(-1).developer, '开发人甲');
        assert.equal(queries.at(-1).store, '37');
        assert.equal(await page.locator('#currentDeveloper').textContent(), '开发人甲');
        await page.screenshot({ path: path.join(output, 'desktop.png'), fullPage: true });

        await page.selectOption('#store', '82');
        assert.equal(await page.locator('#sales').textContent(), '--');
        await page.click('#run');
        await page.waitForFunction(() => document.getElementById('sales').textContent === '1,200.00');
        assert.equal(queries.at(-1).store, '82');
        await page.selectOption('#developer', '开发人乙');
        await page.waitForFunction(() => document.getElementById('store').value === '90');
        assert.equal(await page.locator('#sales').textContent(), '--');
        await page.click('#run');
        await page.waitForFunction(() => document.getElementById('sales').textContent === '1,200.00');
        assert.equal(queries.at(-1).developer, '开发人乙');
        assert.equal(queries.at(-1).store, '90');

        await page.selectOption('#developer', '未匹配');
        await page.waitForFunction(() => document.getElementById('status').textContent.includes('暂无对应店铺'));
        assert.equal(await page.locator('#run').isDisabled(), true);
        assert.equal(await page.locator('#store').isDisabled(), true);

        await page.setViewportSize({ width: 390, height: 844 });
        await page.selectOption('#developer', '开发人甲');
        await page.waitForFunction(() => document.getElementById('store').value === '37');
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
        await page.screenshot({ path: path.join(output, 'mobile.png'), fullPage: true });

        failOptions = true;
        await page.reload();
        await page.waitForFunction(() => document.getElementById('status').textContent.includes('加载失败'));
        await page.click('#developer');
        await page.keyboard.press('Escape');
        await page.waitForFunction(() => document.getElementById('developer').options.length === 4);

        await page.goto('https://sales.test/ordinary');
        assert.equal(await page.locator('#developer').count(), 0);
        await page.fill('#store', '82');
        await page.click('#run');
        await page.waitForFunction(() => document.getElementById('sales').textContent === '1,200.00');
        assert.equal(queries.at(-1).developer, undefined);
        assert.equal(queries.at(-1).store, '82');

        dailyRows = Array.from({ length: 30 }, (_, index) => ({
            date: `2026-11-${String(index + 1).padStart(2, '0')}`,
            sales: 730 + index * 30,
            profit: -430 - (index % 8) * 110,
            margin: -0.55,
        }));
        await page.setViewportSize({ width: 1440, height: 960 });
        await page.click('#run');
        await page.waitForFunction(() => document.querySelectorAll('#rows tr').length === 30);
        assert.equal(await page.locator('.chart-legend').innerText(), '销售额\n毛利润');
        const checkChart = async rows => {
            const drawing = await page.evaluate(rows => {
                const canvas = document.getElementById('chart'), context = canvas.getContext('2d');
                const methods = {}, series = {};
                let points = [];
                for (const key of ['beginPath', 'moveTo', 'lineTo', 'stroke']) methods[key] = context[key];
                context.beginPath = function(...args) { points = []; return methods.beginPath.apply(this, args); };
                for (const key of ['moveTo', 'lineTo']) context[key] = function(x, y) {
                    points.push({ x, y }); return methods[key].call(this, x, y);
                };
                context.stroke = function(...args) {
                    if (['#4f46e5', '#10b981'].includes(this.strokeStyle)) series[this.strokeStyle] = [...points];
                    return methods.stroke.apply(this, args);
                };
                try { result.daily = rows; draw(); }
                finally { for (const [key, method] of Object.entries(methods)) context[key] = method; }
                const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
                let greenPixels = 0;
                for (let i = 0; i < pixels.length; i += 4) {
                    if (pixels[i] < 60 && pixels[i + 1] > 110 && pixels[i + 2] > 60 && pixels[i + 2] < 170 && pixels[i + 3] > 100) greenPixels++;
                }
                return { series, greenPixels, height: canvas.parentElement.clientHeight };
            }, rows);
            for (const color of ['#4f46e5', '#10b981']) {
                assert.equal(drawing.series[color].length, rows.length);
                assert.ok(drawing.series[color].every(point => Number.isFinite(point.y) && point.y >= 18 && point.y <= drawing.height - 42), `${color} points must fit inside the plot`);
            }
            assert.ok(drawing.greenPixels > 0, 'Profit curve or single-day marker must be visible');
        };
        await checkChart(dailyRows);
        await page.screenshot({ path: path.join(output, 'negative-profit-desktop.png'), fullPage: true });
        await page.setViewportSize({ width: 390, height: 844 });
        await checkChart(dailyRows);
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
        await page.screenshot({ path: path.join(output, 'negative-profit-mobile.png'), fullPage: true });
        for (const values of [
            [[1200, 240]], [[0, 0]], [[-200, -400], [-500, -100]],
            [[1200, -100000], [600, 500]], [[-1500, 120], [1000, -300]],
        ]) {
            await checkChart(values.map(([sales, profit], index) => ({ date: `2026-11-0${index + 1}`, sales, profit })));
        }
        assert.deepEqual(errors, []);
        console.log('Browser checks passed: developer/store selection, queries, retry, mobile layout, negative values, zero values, single-day markers, full plot bounds.');
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
