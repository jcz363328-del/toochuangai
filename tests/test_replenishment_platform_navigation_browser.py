import copy
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.sync_api import expect, sync_playwright

from tests.shipping_reference_fixture import REFERENCE
from tests.replenishment_ui_browser import fixture


ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = {
    'amazon': ('/ai/daily-replenishment-operation', '运营部/daily_replenishment_operation.html'),
    'tiktok': ('/ai/daily-replenishment-tiktok', '内容生产工厂/daily_replenishment_tiktok.html'),
    'walmart': ('/ai/walmart-replenishment', '运营部/walmart_workspace.html'),
}


class ReplenishmentNavigationBrowserTests(unittest.TestCase):
    def test_slow_platform_stays_hidden_until_styled_and_cannot_override_latest_selection(self):
        html = '''<nav class="replenishment-platform-switch" data-workspace="inline">
          <a href="/amazon" aria-label="Amazon" aria-current="page">Amazon</a>
          <a href="/tiktok" aria-label="TikTok">TikTok</a>
          <a href="/walmart" aria-label="Walmart">Walmart</a>
        </nav><main>Current inventory</main>'''
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.getenv('PLAYWRIGHT_CHANNEL', 'msedge'), headless=True)
            try:
                page = browser.new_page()
                pending_styles = []

                def handle(route):
                    path = urlparse(route.request.url).path
                    if path == '/delayed.css':
                        pending_styles.append(route)
                    elif path == '/amazon':
                        route.fulfill(content_type='text/html', body=html)
                    else:
                        style = '<link rel="stylesheet" href="/delayed.css">' if path == '/tiktok' else ''
                        route.fulfill(content_type='text/html', body=f'<head>{style}</head><body><main>{path}</main></body>')

                page.route('**/*', handle)
                page.goto('http://replenishment.test/amazon')
                page.add_script_tag(path=ROOT / 'static/js/replenishment-platform-switch.js')
                tiktok = page.get_by_role('link', name='TikTok', exact=True)
                walmart = page.get_by_role('link', name='Walmart', exact=True)
                tiktok.click()
                expect(tiktok).to_have_attribute('aria-busy', 'true')
                expect(page.locator('#workspace-initial')).to_be_visible()
                expect(page.locator('iframe[title="TikTok"]')).to_be_hidden()
                walmart.click()
                expect(walmart).to_have_attribute('aria-current', 'page')
                expect(page.locator('iframe[title="Walmart"]')).to_be_visible()
                self.assertEqual(1, len(pending_styles))
                pending_styles[0].fulfill(content_type='text/css', body='body { margin: 0; }')
                expect(page.locator('iframe[title="TikTok"]')).to_have_attribute('data-loaded', 'true')
                expect(walmart).to_have_attribute('aria-current', 'page')
                expect(page.locator('iframe[title="TikTok"]')).to_be_hidden()
                tiktok.click()
                expect(tiktok).to_have_attribute('aria-current', 'page')
                expect(page.locator('iframe[title="TikTok"]')).to_be_visible()
            finally:
                browser.close()

    def test_other_platforms_wait_for_initial_inventory_before_warming(self):
        html = '''<nav class="replenishment-platform-switch" data-workspace="inline">
          <a href="/amazon" aria-label="Amazon" aria-current="page">Amazon</a>
          <a href="/tiktok" aria-label="TikTok">TikTok</a>
          <a href="/walmart" aria-label="Walmart">Walmart</a>
        </nav><main>Loading inventory</main>'''
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.getenv('PLAYWRIGHT_CHANNEL', 'msedge'), headless=True)
            try:
                page = browser.new_page()
                page.route('**/*', lambda route: route.fulfill(content_type='text/html',
                    body=html if urlparse(route.request.url).path == '/amazon' else '<main>Platform</main>'))
                page.goto('http://replenishment.test/amazon')
                page.add_script_tag(path=ROOT / 'static/js/replenishment-platform-switch.js')
                # Document load alone must not start background requests while
                # the initial inventory API is still pending.
                page.wait_for_timeout(2000)
                expect(page.locator('#workspace-platforms iframe')).to_have_count(0)
                page.evaluate("window.dispatchEvent(new Event('replenishment:data-ready'))")
                expect(page.locator('#workspace-platforms iframe')).to_have_count(2)
                expect(page.locator('#workspace-initial')).to_be_visible()
            finally:
                browser.close()

    def test_cached_first_page_is_direct_and_platform_views_are_preserved(self):
        env = Environment(loader=FileSystemLoader(ROOT / 'templates'), autoescape=select_autoescape())
        pages = {key: path for key, (path, _) in PLATFORMS.items()}

        def url_for(endpoint, **kwargs):
            if endpoint == 'static':
                return '/static/' + kwargs['filename']
            if endpoint.endswith('.page'):
                key = {'daily_replenishment_operation': 'amazon',
                       'daily_replenishment_tiktok': 'tiktok',
                       'walmart_replenishment': 'walmart'}[endpoint.split('.')[0]]
                return pages[key]
            return '/api/' + endpoint

        env.globals['url_for'] = url_for
        data = fixture()
        data['snapshot'].update(client_cache_key='regression:v1:current', client_cache_prefix='regression:v1:')
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.getenv('PLAYWRIGHT_CHANNEL', 'msedge'), headless=True,
                                                 ignore_default_args=['--hide-scrollbars'])
            try:
                for initial in PLATFORMS:
                    with self.subTest(initial=initial):
                        entry_width = {'amazon': 1440, 'tiktok': 800, 'walmart': 390}[initial]
                        context = browser.new_context(viewport={'width': entry_width, 'height': 1000})
                        try:
                            page = context.new_page()
                            errors, documents, data_requests, switch_scripts = [], [], [], []
                            page.on('pageerror', lambda error: errors.append(str(error)))
                            page.add_init_script('''
                                localStorage.setItem('regression:v1:current', JSON.stringify({
                                    day: new Date(Date.now() + 8 * 3600000).toISOString().slice(0,10),
                                    data: %s
                                }));
                            ''' % json.dumps(data))

                            def handle(route):
                                url = urlparse(route.request.url)
                                if route.request.resource_type == 'document':
                                    documents.append(url.path)
                                platform = next((key for key, (path, _) in PLATFORMS.items() if path == url.path), None)
                                if platform:
                                    embedded = parse_qs(url.query).get('embedded') == ['1']
                                    html = env.get_template(PLATFORMS[platform][1]).render(
                                        request=SimpleNamespace(args={'embedded': '1'} if embedded else {}),
                                        platform_workspace=not embedded, snapshot=data['snapshot'],
                                        initial_data=None, operator_stores=['1', '2'], can_write=False,
                                        platform_name='沃尔玛' if platform == 'walmart' else None,
                                        shipping_p90_reference=REFERENCE,
                                        purchase_defaults={'trigger_d': 30, 'target_d': 45, 'd_min_daily_sales': 5, 'min_order_gap': 50})
                                    route.fulfill(content_type='text/html', body=html)
                                elif url.path.endswith('/replenishment-platform-switch.js'):
                                    switch_scripts.append(route)
                                elif url.path.startswith('/static/'):
                                    route.fulfill(path=ROOT / url.path.lstrip('/'))
                                elif url.path.endswith('.data'):
                                    data_requests.append(url.path)
                                    route.fulfill(json=copy.deepcopy(data))
                                elif url.path.endswith('.table_preferences'):
                                    route.fulfill(json={'success': True, 'preferences': None})
                                else:
                                    route.fulfill(json={'success': True, 'parameters': {}})

                            page.route('**/*', handle)
                            page.goto('http://replenishment.test' + pages[initial], wait_until='commit')
                            expect(page.locator('#grid tbody tr[data-index]').first).to_be_visible()
                            nav = page.locator('.replenishment-platform-switch')
                            expect(nav).to_have_css('display', 'flex')
                            first_paint_bounds = nav.bounding_box()
                            self.assertEqual(1, len(switch_scripts))
                            switch_scripts[0].fulfill(path=ROOT / 'static/js/replenishment-platform-switch.js')
                            expect(page.locator('#workspace-initial #grid tbody tr[data-index]').first).to_be_visible()
                            ready_bounds = nav.bounding_box()
                            for axis in ('x', 'y', 'width', 'height'):
                                self.assertAlmostEqual(first_paint_bounds[axis], ready_bounds[axis], delta=0.1,
                                                       msg=f'{initial}: platform switch moved during initialization on {axis}')
                            self.assertEqual(1, documents.count(pages[initial]))
                            self.assertEqual(0, page.locator('#workspace-platforms iframe:not([hidden])').count())
                            if initial != 'walmart':
                                endpoint = 'daily_replenishment_operation' if initial == 'amazon' else 'daily_replenishment_tiktok'
                                self.assertNotIn('/api/' + endpoint + '.data', data_requests)
                            page.locator('#workspace-initial #search').fill('TK-001')
                            initial_nav_bounds = page.locator('.replenishment-platform-switch').bounding_box()
                            initial_page_bounds = page.locator('#workspace-initial .page').bounding_box()
                            other = next(key for key in PLATFORMS if key != initial)
                            label = {'amazon': 'Amazon', 'tiktok': 'TikTok', 'walmart': 'Walmart'}[other]
                            page.get_by_role('link', name=label, exact=True).click()
                            expect(page).to_have_url('http://replenishment.test' + pages[other])
                            expect(page.frame_locator('#workspace-platforms iframe:not([hidden])').locator('#grid tbody tr[data-index]').first).to_be_visible()
                            switched_nav_bounds = page.locator('.replenishment-platform-switch').bounding_box()
                            switched_page_bounds = page.frame_locator('#workspace-platforms iframe:not([hidden])').locator('.page').bounding_box()
                            for axis in ('x', 'width'):
                                self.assertAlmostEqual(initial_page_bounds[axis], switched_page_bounds[axis], delta=0.5,
                                                       msg=f'{initial}: content area moved on {axis}')
                            for axis in ('x', 'y', 'width', 'height'):
                                self.assertAlmostEqual(initial_nav_bounds[axis], switched_nav_bounds[axis], delta=0.5,
                                                       msg=f'{initial}: platform switch moved on {axis}')
                            initial_label = {'amazon': 'Amazon', 'tiktok': 'TikTok', 'walmart': 'Walmart'}[initial]
                            page.get_by_role('link', name=initial_label, exact=True).click()
                            expect(page.locator('#workspace-initial')).to_be_visible()
                            expect(page.locator('#workspace-initial #search')).to_have_value('TK-001')
                            self.assertEqual(1, documents.count(pages[initial]))
                            if initial == 'amazon':
                                output = ROOT / 'outputs' / 'replenishment-ui'
                                output.mkdir(parents=True, exist_ok=True)
                                page.screenshot(path=output / 'direct-entry-desktop.png')
                                page.set_viewport_size({'width': 390, 'height': 844})
                                expect(page.get_by_role('link', name='Amazon', exact=True)).to_be_visible()
                                self.assertFalse(page.evaluate('document.documentElement.scrollWidth > innerWidth'))
                                page.screenshot(path=output / 'direct-entry-mobile.png')
                            page.go_back()
                            expect(page.locator('#workspace-initial')).to_be_hidden()
                            page.go_forward()
                            expect(page.locator('#workspace-initial #search')).to_have_value('TK-001')
                            third = next(key for key in PLATFORMS if key not in (initial, other))
                            for width in (1440, 800, 390):
                                page.set_viewport_size({'width': width, 'height': 1000})
                                bounds = page.locator('.replenishment-platform-switch').bounding_box()
                                content_bounds = page.locator('#workspace-initial .page').bounding_box()
                                page.evaluate('''() => {
                                    window.platformSamples = [];
                                    window.samplingPlatforms = true;
                                    const sample = () => {
                                        const nav = document.querySelector('.replenishment-platform-switch');
                                        const iframe = document.querySelector('#workspace-platforms iframe:not([hidden])');
                                        const content = iframe ? iframe.contentDocument?.querySelector('.page')
                                            : document.querySelector('#workspace-initial:not([hidden]) .page');
                                        if (content) {
                                            const rect = content.getBoundingClientRect();
                                            window.platformSamples.push({nav: nav.getBoundingClientRect().toJSON(),
                                                content: {x: rect.x + (iframe?.getBoundingClientRect().x || 0), width: rect.width}});
                                        }
                                        if (window.samplingPlatforms) requestAnimationFrame(sample);
                                    };
                                    requestAnimationFrame(sample);
                                }''')
                                for target in (other, third, initial):
                                    label = {'amazon': 'Amazon', 'tiktok': 'TikTok', 'walmart': 'Walmart'}[target]
                                    page.get_by_role('link', name=label, exact=True).click()
                                    expect(page.get_by_role('link', name=label, exact=True)).to_have_attribute('aria-current', 'page')
                                    page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
                                    after = page.locator('.replenishment-platform-switch').bounding_box()
                                    for axis in ('x', 'y', 'width', 'height'):
                                        self.assertAlmostEqual(bounds[axis], after[axis], delta=0.5,
                                                               msg=f'{initial} -> {target} at {width}px: moved on {axis}')
                                samples = page.evaluate('() => { window.samplingPlatforms = false; return window.platformSamples; }')
                                self.assertTrue(samples)
                                for sample in samples:
                                    for axis in ('x', 'y', 'width', 'height'):
                                        self.assertAlmostEqual(bounds[axis], sample['nav'][axis], delta=0.5,
                                                               msg=f'{initial} at {width}px: switch moved between frames on {axis}')
                                    for axis in ('x', 'width'):
                                        self.assertAlmostEqual(content_bounds[axis], sample['content'][axis], delta=0.5,
                                                               msg=f'{initial} at {width}px: content moved between frames on {axis}')
                                self.assertFalse(page.evaluate('document.documentElement.scrollWidth > innerWidth'))
                            if initial == 'walmart':
                                expect(page.locator('#slowMovingTab')).to_have_count(0)
                            else:
                                reports = []
                                def empty_report(route):
                                    reports.append(urlparse(route.request.url).path)
                                    route.fulfill(json={'success': True, 'stores': [], 'items': []})

                                page.route('**/*.slow_moving', empty_report)
                                page.locator('#slowMovingTab').click()
                                expect(page.locator('#slowStatus')).to_contain_text('暂无滞销报表')
                                target = 'TikTok' if initial == 'amazon' else 'Amazon'
                                page.get_by_role('link', name=target, exact=True).click()
                                frame = page.frame_locator('#workspace-platforms iframe:not([hidden])')
                                expect(frame.locator('#slowStatus')).to_contain_text('暂无滞销报表')
                                self.assertCountEqual(reports, ['/api/daily_replenishment_operation.slow_moving',
                                                                '/api/daily_replenishment_tiktok.slow_moving'])
                                page.get_by_role('link', name=initial_label, exact=True).click()
                                page.locator('[data-name="日常补货"]').click()
                                expect(page.locator('#search')).to_be_visible()
                                expect(page.locator('#search')).to_have_value('TK-001')
                            self.assertEqual([], errors)
                        finally:
                            context.close()
            finally:
                browser.close()


if __name__ == '__main__':
    unittest.main()
