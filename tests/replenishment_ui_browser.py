"""Run with Python + Jinja2 + Playwright; all API responses are isolated fixtures."""
import os
import unittest
from pathlib import Path
from urllib.parse import urlparse

from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'outputs' / 'replenishment-ui'
COLUMNS = ['运营', '店铺', '分类', 'SKU', '本地库存', '美东库存', '美西库存', 'FBT-US库存', 'FBT-UK库存', '总库存', '采购在途', '11.25-12.01销量', '日均销量', 'K值', '不含待到货量的可售天数', '含待到货量的可售天数', '订货量', '订货后可售天数', '备注', '近期发样品数', '近期发布视频个数', '近期发布视频播放量']


def fixture():
    rows = [
        ['测试运营', '1', 'A', 'TK-001', 50, 30, 20, 40, 10, 150, 50, 70, 10, .4, 15, 20, 200, 40, '补充库存', 3, 8, 12000],
        ['测试运营', '2', 'B', 'TK-002', 0, 0, 0, 0, 0, 0, 0, 35, 5, -.2, 0, 0, 0, 0, '暂无库存', 0, 2, 3000],
    ]
    return {'success': True, 'snapshot': {'available': True, 'download_available': True, 'modified_at': '2026-12-02 09:00'},
            'stores': ['1', '2'], 'generation': {'sales_start': '2026-11-25', 'sales_end': '2026-12-01'},
            'sheets': {'日常补货': {'columns': COLUMNS, 'rows': rows, 'comments': {'0': {'16': '到货时效：6天，3次'}}, 'styles': {'0': {'3': ['mark-ocean'], '12': ['mark-sales-rise']}}},
                       'SKU销量': {'columns': ['SKU', '日期', '销量'], 'rows': [[sku, f'2026-11-{25+i}', (i+1)*2] for sku in ['TK-001', 'TK-002'] for i in range(6)] + [[sku, '2026-12-01', 14] for sku in ['TK-001', 'TK-002']]},
                       '数据源': {'columns': ['SKU', '库存'], 'rows': [['TK-001', 150]]},
                       '站点销量库存': {'columns': ['SKU', '站点', '库存'], 'rows': [['TK-001', 'US', 140]]}}}


class ReplenishmentBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(channel=os.getenv('PLAYWRIGHT_CHANNEL', 'msedge'), headless=True)
        OUTPUT.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.context = self.browser.new_context(viewport={'width': 1440, 'height': 1000}, accept_downloads=True)
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.errors = []
        self.writes = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))

    def open_page(self, platform='tiktok', writable=True, empty=False):
        data = fixture()
        env = Environment(loader=FileSystemLoader(ROOT / 'templates'), autoescape=select_autoescape())
        env.globals['url_for'] = lambda endpoint, **kwargs: '/static/' + kwargs['filename'] if endpoint == 'static' else '/api/' + endpoint
        template = '内容生产工厂/daily_replenishment_tiktok.html' if platform == 'tiktok' else '运营部/daily_replenishment_operation.html'
        html = env.get_template(template).render(snapshot=data['snapshot'], can_write=writable, operator_stores=['1', '2'], initial_data=None if empty else data)

        def route_request(route):
            request = route.request
            path = urlparse(request.url).path
            if path == '/':
                route.fulfill(content_type='text/html', body=html)
            elif path.startswith('/static/'):
                asset = (ROOT / path.lstrip('/')).resolve()
                if not asset.is_relative_to(ROOT / 'static'):
                    route.abort()
                    return
                route.fulfill(path=asset)
            elif path.endswith('.data') and empty:
                route.fulfill(status=404, json={'success': False})
            elif path.endswith('.table_preferences'):
                route.fulfill(json={'success': True, 'preferences': None})
            elif path.endswith('.update_order_quantities'):
                body = request.post_data_json
                self.writes.append((path, body))
                for change in body['changes']:
                    data['sheets']['日常补货']['rows'][change['index']][16] = change['quantity']
                route.fulfill(json=data)
            elif path.endswith('.refresh'):
                self.writes.append((path, request.post_data))
                route.fulfill(status=500, json={'success': False, 'message': '测试刷新失败'})
            elif path.endswith('.purchase_plan'):
                self.writes.append((path, request.post_data_json))
                route.fulfill(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers={'Content-Disposition': 'attachment; filename="purchase.xlsx"'}, body=b'fixture export')
            elif path.endswith('.data'):
                route.fulfill(json=data)
            else:
                route.fulfill(json={'success': True, 'parameters': {}, 'items': []})

        self.page.route('**/*', route_request)
        self.page.goto('http://replenishment.test/')
        if not empty:
            expect(self.page.locator('#grid tbody tr[data-index]').first).to_be_visible()

    def test_tiktok_workflow_and_responsive_layout(self):
        self.open_page()
        page = self.page
        expect(page.locator('[data-quick="order"]')).to_have_class('chip active')
        expect(page.locator('#grid tbody tr[data-index]')).to_have_count(1)
        expect(page.locator('.sales-spark canvas').first).to_be_visible()
        page.locator('.sales-spark').first.focus()
        page.keyboard.press('ArrowLeft')
        expect(page.locator('.sales-echarts-tooltip').first).to_be_visible()
        page.locator('[data-quick="all"]').click()
        page.locator('#search').fill('TK-002')
        expect(page.locator('#grid tbody tr[data-index]')).to_have_count(1)
        page.locator('#search').fill('')
        expect(page.locator('#grid tbody tr[data-index]')).to_have_count(2)
        page.locator('[data-quick="order"]').click()
        expect(page.locator('#grid tbody tr[data-index]')).to_have_count(1)
        page.locator('[data-quick="all"]').click()
        page.locator('#grid .sku-code').first.click()
        expect(page.locator('#drawer')).to_be_visible()
        expect(page.locator('.trend-large canvas')).to_be_visible()
        expect(page.locator('.annotation-card')).to_have_count(4)
        page.locator('.annotation-extras summary').click()
        expect(page.locator('.annotation-raw')).to_have_text('到货时效：6天，3次')
        page.keyboard.press('Escape')
        expect(page.locator('#drawer')).to_be_hidden()
        page.locator('#paramsBtn').click()
        page.locator('#recentDays').fill('14')
        page.locator('#paramsSave').click()
        expect(page.locator('#paramsDialog')).to_be_hidden()
        page.locator('#paramsBtn').click()
        page.locator('#recentDays').fill('21')
        page.locator('#paramsCancel').click()
        expect(page.locator('#recentDays')).to_have_value('14')
        page.locator('[data-qty-row="0"]').fill('240')
        page.locator('[data-qty-row="0"]').press('Tab')
        expect(page.locator('#saveQuantities')).to_be_enabled()
        page.locator('#saveQuantities').click()
        expect(page.locator('#saveQuantities')).to_be_disabled()
        self.assertEqual(self.writes[-1][1]['changes'][0]['quantity'], 240)
        page.locator('#shippingPlan').click()
        expect(page.locator('#purchasePlanDialog')).to_be_visible()
        with page.expect_download():
            page.locator('#purchasePlanExport').click()
        self.assertTrue(any(path.endswith('.purchase_plan') for path, _ in self.writes))
        expect(page.locator('#purchasePlanDialog')).to_be_hidden()
        with page.expect_download() as download:
            page.locator('#exportBtn').click()
        csv = Path(download.value.path()).read_text(encoding='utf-8-sig')
        self.assertNotIn('undefined', csv.splitlines()[0])
        page.locator('[data-name="SKU销量"]').click()
        expect(page.locator('#activeSheetName')).to_have_text('SKU销量')
        expect(page.locator('.sales-spark')).to_have_count(0)
        page.locator('[data-name="日常补货"]').click()
        page.screenshot(path=OUTPUT / 'tiktok-desktop.png', full_page=True)
        page.on('dialog', lambda dialog: dialog.accept())
        page.locator('#refresh').click()
        expect(page.locator('#refreshError')).to_have_text('刷新失败：测试刷新失败')
        self.assertIn('14', self.writes[-1][1])
        for width in (768, 390):
            page.set_viewport_size({'width': width, 'height': 1000})
            self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
            page.locator('#paramsBtn').click()
            box = page.locator('#paramsDialog').bounding_box()
            self.assertGreaterEqual(box['x'], 0)
            self.assertLessEqual(box['x'] + box['width'], width)
            page.screenshot(path=OUTPUT / f'tiktok-params-{width}.png', full_page=True)
            page.locator('#paramsCancel').click()
        self.assertEqual([], self.errors)

    def test_readonly_and_empty_states(self):
        self.open_page(writable=False, empty=True)
        expect(self.page.locator('#grid')).to_contain_text('尚未生成')
        expect(self.page.locator('#refresh')).to_have_count(0)
        self.assertEqual([], self.errors)

    def test_amazon_shared_styles_remain_usable(self):
        self.open_page(platform='amazon')
        self.assertEqual('rgb(255, 223, 36)', self.page.locator('.brand-mark').evaluate('(el) => getComputedStyle(el).backgroundColor'))
        self.assertEqual('64px', self.page.locator('.topbar').evaluate('(el) => getComputedStyle(el).minHeight'))
        self.page.screenshot(path=OUTPUT / 'amazon-desktop.png', full_page=True)
        self.assertEqual([], self.errors)


if __name__ == '__main__':
    unittest.main()
