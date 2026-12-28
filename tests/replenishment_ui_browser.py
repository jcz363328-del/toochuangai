"""Run with Python + Jinja2 + Playwright; all API responses are isolated fixtures."""
import os
import unittest
from pathlib import Path
from urllib.parse import urlparse
from uuid import UUID

from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.sync_api import sync_playwright, expect
from tests.shipping_reference_fixture import REFERENCE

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

    def open_page(self, platform='tiktok', writable=True, empty=False, purchase_targets=None, data_override=None, lazy_sheets=False, hold_charts=False, test_stores=None, pending=False):
        data = data_override or fixture()
        initial_data = {**data, 'sheets': {'日常补货': data['sheets']['日常补货']}} if lazy_sheets else data
        env = Environment(loader=FileSystemLoader(ROOT / 'templates'), autoescape=select_autoescape())
        env.globals['url_for'] = lambda endpoint, **kwargs: '/static/' + kwargs['filename'] if endpoint == 'static' else '/api/' + endpoint
        template = {'tiktok': '内容生产工厂/daily_replenishment_tiktok.html', 'walmart': '运营部/walmart_workspace.html'}.get(platform, '运营部/daily_replenishment_operation.html')
        snapshot = {'pending': True, 'client_cache_prefix': data['snapshot']['client_cache_prefix']} if pending else data['snapshot']
        html = env.get_template(template).render(snapshot=snapshot, can_write=writable, operator_stores=['1', '2'], initial_data=None if empty or pending else initial_data,
            test_stores=test_stores or [], shipping_p90_reference=REFERENCE, purchase_targets=purchase_targets or {}, platform_name='沃尔玛' if platform == 'walmart' else None,
            purchase_defaults={'trigger_d': 30, 'target_d': 45, 'd_min_daily_sales': 5, 'min_order_gap': 50})

        self.held_charts = []
        parameters = dict(target_a=80, target_b=65, target_c=55, low_margin_listing_days=60,
                          low_margin_recent_days=30, low_margin_threshold=0.1)
        self.settings = dict(success=True, parameters=parameters, feishu_enabled=False,
                             write_stores=['1', '2'] if writable else [], purchase_stores=None)
        self.parameter_saves = []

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
                if hold_charts and path.endswith('/echarts.min.js'):
                    self.held_charts.append(route)
                    return
                route.fulfill(path=asset)
            elif path.endswith('.data') and empty:
                route.fulfill(status=404, json={'success': False})
            elif path.endswith('.table_preferences'):
                route.fulfill(json={'success': True, 'preferences': None})
            elif path.endswith('.operation_parameters'):
                if request.method == 'PUT':
                    body = request.post_data_json
                    self.parameter_saves.append(body)
                    self.settings.update(parameters={key: body[key] for key in parameters},
                                         feishu_enabled=body['feishu_enabled'], purchase_stores=body['purchase_stores'])
                route.fulfill(json=self.settings)
            elif path.endswith('.shipping_p90'):
                route.fulfill(json={'success': True, 'reference': REFERENCE})
            elif path.endswith('.update_order_quantities'):
                body = request.post_data_json
                self.writes.append((path, body))
                for change in body['changes']:
                    data['sheets']['日常补货']['rows'][change['index']][16] = change['quantity']
                route.fulfill(json=data)
            elif path.endswith('.refresh'):
                self.writes.append((path, request.post_data))
                route.fulfill(status=500, json={'success': False, 'message': '测试刷新失败'})
            elif path.endswith('.purchase_parameters'):
                self.writes.append((path, request.post_data_json))
                route.fulfill(json={'success': True, 'parameters': request.post_data_json})
            elif path.endswith('.purchase_plan'):
                self.writes.append((path, request.post_data_json))
                route.fulfill(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers={'Content-Disposition': 'attachment; filename="purchase.xlsx"'}, body=b'fixture export')
            elif path.endswith('.create_sellfox_purchase_plan'):
                self.writes.append((path, request.post_data_json))
                route.fulfill(json={'success': True, 'message': '已在赛狐保存采购计划', 'item_count': 1, 'creator': '测试运营'})
            elif path.endswith('.sea_shipping_recommendations') and request.method == 'POST':
                body = request.post_data_json
                self.writes.append((path, body))
                route.fulfill(json={'success': True, 'added': len(body['skus']), 'skipped': 0, 'skus': body['skus']})
            elif path.endswith('.data'):
                route.fulfill(json=data)
            else:
                route.fulfill(json={'success': True, 'parameters': {}, 'items': []})

        self.page.route('**/*', route_request)
        self.page.goto('http://replenishment.test/', wait_until='commit' if hold_charts else 'load')
        if not empty:
            expect(self.page.locator('#grid tbody tr[data-index]').first).to_be_visible()

    def test_amazon_validates_browser_cache_before_showing_rows_and_recovers_from_corruption(self):
        data = fixture()
        prefix = 'daily-replenishment-operation:v4:fixture:'
        key = prefix + '123456:0123456789abcdef'
        data['snapshot'].update(client_cache_prefix=prefix, client_cache_key=key)
        requests = []
        self.page.on('request', lambda request: requests.append(request.url))
        self.open_page('amazon', data_override=data, pending=True)
        page = self.page
        self.assertFalse(any(url.endswith('.operation_parameters') for url in requests))
        self.assertFalse(any('echarts.min.js' in url for url in requests))
        self.assertLess(next(i for i, url in enumerate(requests) if '.data?view=initial' in url),
                        next(i for i, url in enumerate(requests) if 'amazon-wordmark.png' in url))
        pending = []
        endpoint = '**/api/daily_replenishment_operation.data?view=initial'
        page.route(endpoint, lambda route: pending.append(route), times=1)
        with page.expect_request(endpoint):
            page.reload(wait_until='domcontentloaded')
        expect(page.locator('#grid')).to_contain_text('正在读取今日补货数据')
        expect(page.locator('#grid tr[data-index]')).to_have_count(0)
        self.assertEqual(f'W/"{key}"', pending[0].request.headers['if-none-match'])
        pending[0].fulfill(status=304)
        expect(page.locator('#grid tr[data-index]').first).to_contain_text('TK-001')
        page.evaluate("key => localStorage.setItem(key, '{')", key)
        data['sheets']['日常补货']['rows'][0][3] = 'NEW-SKU'
        page.route(endpoint, lambda route: route.fulfill(status=304), times=1)
        page.reload()
        expect(page.locator('#grid tr[data-index]').first).to_contain_text('NEW-SKU')
        self.assertEqual([], self.errors)

    def test_amazon_fba_arrivals_in_table_detail_and_csv(self):
        data = fixture()
        data['snapshot'].update(client_cache_prefix='fba:test:', client_cache_key='fba:test:1')
        data['sheets']['FBA发货'] = {
            'columns': ['国', '分类', '仓', '店', 'ASIN', 'SKU', 'FBA库存', 'FBA在途', '本地库存', '今日到货量',
                        '15天销量', '有库存的天数', '日均销量', 'FBA可售天数', '发货量', '发货后FBA可售天数'],
            'rows': [['美国', 'A', '美国', '1', 'ASIN-A', 'SKU-A', 80, 20, 50, 72, 150, 15, 10, 10, 30, 13],
                     ['美国', 'A', '美国', '1', 'ASIN-B', 'SKU-B', 20, 10, 15, 0, 30, 15, 2, 15, 0, 15]],
        }
        self.open_page('amazon', data_override=data)
        page = self.page
        tab = page.locator('[data-name="FBA发货"]')
        tab.click()
        expect(page.locator('#grid th[data-col="9"] .th-name')).to_have_text('今日到货量')
        self.assertIn('同一 SKU', page.get_by_role('button', name='今日到货量说明').get_attribute('title'))
        arrivals = page.locator('#grid tbody td[data-col="9"]')
        expect(arrivals).to_have_text(['72', '0'])
        expect(arrivals.locator('input')).to_have_count(0)
        expect(page.locator('[data-fba-qty="0"]')).to_have_value('30')
        with page.expect_download() as download:
            page.locator('#exportBtn').click()
        lines = download.value.path().read_text(encoding='utf-8-sig').splitlines()
        self.assertEqual('72', dict(zip(lines[0].split(','), lines[1].split(',')))['今日到货量'])
        page.locator('#grid .sku-code').first.click()
        expect(page.locator('.fba-field').filter(has_text='今日到货量').locator('strong')).to_have_text('72')
        data['sheets']['FBA发货']['rows'][0][9] = 85
        page.reload()
        tab.click()
        expect(arrivals).to_have_text(['85', '0'])
        self.assertEqual([], self.errors)

    def test_amazon_card_switch_and_parameters(self):
        self.open_page(platform="amazon", test_stores=["1", "2"])
        page = self.page
        parameters = self.settings["parameters"]
        received = self.parameter_saves
        trials = []
        def test_card(route):
            trials.append(route.request.post_data_json)
            b = self.settings["parameters"]["target_b"]
            route.fulfill(json={"success": True, "message": f"已发送给本人，2 号店共 3 项、4,000 件。B 类 {b} 天。"})
        page.route('**/api/daily_replenishment_operation.send_feishu_test', test_card)
        page.reload()
        page.locator('#paramsBtn').click()
        toggle = page.get_by_role("switch", name="飞书每日补货提醒")
        expect(toggle).to_have_attribute("aria-checked", "false")
        trial = page.get_by_role("button", name="立即发送测试")
        expect(page.locator("#feishuTestHint")).to_contain_text("真实采购计划")
        expect(page.locator("#feishuTestHint")).to_contain_text("我已保存的 A/B/C 目标天数")
        expect(trial).to_be_disabled()
        page.get_by_label("测试店铺").select_option("2")
        trial.click()
        expect(page.get_by_role("status").filter(has_text="4,000 件")).to_be_visible()
        self.assertEqual([{"store": "2"}], trials)
        self.assertEqual([], received)
        expect(toggle).to_have_attribute("aria-checked", "false")
        toggle.click()
        expect(toggle).to_have_attribute("aria-checked", "true")
        page.locator("#paramsCancel").click()
        page.locator("#paramsBtn").click()
        expect(toggle).to_have_attribute("aria-checked", "false")
        toggle.click()
        page.locator("#targetDaysB").fill("95")
        expect(trial).to_be_disabled()
        expect(page.locator("#feishuTestUnsaved")).to_be_visible()
        page.locator("#paramsSave").click()
        expect(page.locator("#paramsDialog")).to_be_hidden()
        self.assertEqual([dict(parameters, target_b=95, feishu_enabled=True, purchase_stores=["1", "2"])], received)
        page.reload()
        page.locator("#paramsBtn").click()
        expect(toggle).to_have_attribute("aria-checked", "true")
        expect(page.locator("#targetDaysB")).to_have_value("95")
        page.get_by_label("测试店铺").select_option("2")
        expect(page.locator("#feishuTestUnsaved")).to_be_hidden()
        trial.click()
        expect(page.locator("#feishuTestResult")).to_contain_text("B 类 95 天")
        page.set_viewport_size({"width": 375, "height": 690})
        expect(toggle).to_be_visible()
        self.assertTrue(page.locator('#paramsDialog').evaluate('(e)=>e.scrollWidth <= e.clientWidth+1'))
        toggle.click()
        page.locator("#paramsSave").click()
        expect(page.locator("#paramsDialog")).to_be_hidden()
        self.assertFalse(received[-1]["feishu_enabled"])
        self.assertEqual([{"store": "2"}, {"store": "2"}], trials)
        self.assertEqual([], self.errors)

    def test_amazon_margin_preview_follows_draft_restore_and_save(self):
        self.open_page("amazon", test_stores=["1", "2"])
        page = self.page
        self.settings.update(write_stores=list(map(str, range(1, 85))), purchase_stores=["28"],
                             sales_reference=dict(days=15, max_days=15, end="2026-12-19"))
        self.settings["parameters"].update(low_margin_listing_days=45, low_margin_recent_days=14)
        preview = page.locator("#marginPreview")
        page.locator("#paramsBtn").click()
        expect(preview).to_contain_text("毛利率 ≤ 10%")
        expect(page.locator(".op-analysis input")).to_have_count(1)
        expect(page.locator("#listingDays, #recentDays")).to_have_count(0)
        expect(page.locator("#purchaseStoreCount")).to_have_text("已选 1 / 84 家")
        page.locator("#marginThreshold").fill("8.25")
        expect(preview).to_contain_text("毛利率 ≤ 8.25%")
        expect(page.locator("#salesReferenceDays")).to_have_value("15")
        page.locator("#paramsCancel").click()
        self.assertEqual([], self.parameter_saves)
        page.locator("#paramsBtn").click()
        expect(preview).to_contain_text("毛利率 ≤ 10%")
        page.set_viewport_size({"width": 375, "height": 690})
        page.locator("#marginThreshold").fill("101")
        expect(preview).to_contain_text("0 到 100")
        page.locator("#paramsSave").click()
        self.assertEqual([], self.parameter_saves)
        page.locator("#marginThreshold").fill("8.25")
        expect(preview).to_contain_text("≤ 8.25%")
        expect(page.locator("#paramsSave")).to_be_in_viewport()
        self.assertTrue(page.locator(".op-params-body").evaluate("el => el.scrollWidth <= el.clientWidth"))
        page.locator("#paramsSave").click()
        expect(page.locator("#paramsDialog")).to_be_hidden()
        self.assertEqual(0.0825, self.parameter_saves[0]["low_margin_threshold"])
        self.assertEqual(45, self.parameter_saves[0]["low_margin_listing_days"])
        self.assertEqual(14, self.parameter_saves[0]["low_margin_recent_days"])
        self.assertEqual(["28"], self.parameter_saves[0]["purchase_stores"])
        page.locator("#paramsBtn").click()
        expect(preview).to_contain_text("毛利率 ≤ 8.25%")
        self.assertEqual([], self.errors)

    def test_compact_amazon_settings_show_selection_and_expand_on_demand(self):
        self.open_page("amazon")
        page = self.page
        self.settings.update(write_stores=list(map(str, range(1, 85))), purchase_stores=["4"],
                             sales_reference=dict(days=15, max_days=15, end="2026-12-19"),
                             feishu_hint="当前环境已暂停自动推送，仍可手动测试。")
        page.locator("#paramsBtn").click()
        toggle = page.locator("#purchaseStoreToggle")
        summary = page.locator("#purchaseStoreSummary")
        panel = page.locator("#purchaseStorePanel")
        expect(summary).to_have_text("4 号店")
        expect(toggle).to_have_attribute("aria-expanded", "false")
        expect(panel).to_be_hidden()
        expect(page.locator("#feishuReminderState")).to_have_text("自动推送已暂停")
        expect(page.locator("#marginPreview")).to_be_hidden()
        page.get_by_role("button", name="参数说明").click()
        expect(page.locator("#marginPreview")).to_be_visible()
        expect(panel).to_be_hidden()
        page.get_by_role("button", name="参数说明").click()
        for width in (1366, 610, 390, 320):
            page.set_viewport_size({"width": width, "height": 700})
            expect(page.locator("#paramsSave")).to_be_in_viewport()
            self.assertTrue(page.locator(".op-params-body").evaluate(
                "e => e.clientWidth >= e.scrollWidth && e.clientHeight >= e.scrollHeight"))
        toggle.press("Enter")
        expect(panel).to_be_visible()
        expect(page.locator("#purchaseStoreCount")).to_have_text("已选 1 / 84 家")
        page.locator("#purchaseStoreSearch").fill("82")
        page.locator('#purchaseStoreList input[value="82"]').check()
        toggle.click()
        expect(panel).to_be_hidden()
        expect(summary).to_have_text("4、82 号店")
        page.locator("#paramsSave").click()
        expect(page.locator("#paramsDialog")).to_be_hidden()
        self.assertEqual(["4", "82"], self.parameter_saves[-1]["purchase_stores"])
        page.locator("#paramsBtn").click()
        expect(summary).to_have_text("4、82 号店")
        expect(panel).to_be_hidden()
        self.assertEqual([], self.errors)

    def test_amazon_reopens_with_current_write_permissions_without_reloading(self):
        self.open_page("amazon")
        page = self.page
        shops = page.locator("#purchaseStoreList")
        page.locator("#paramsBtn").click()
        expect(shops.locator("input:checked")).to_have_count(2)
        page.locator("#purchaseStoreToggle").click()
        shops.locator('input[value="1"]').uncheck()
        page.locator("#paramsSave").click()
        expect(page.locator("#paramsDialog")).to_be_hidden()
        self.assertEqual(["2"], self.parameter_saves[-1]["purchase_stores"])

        # A grant adds an option, without expanding a previously saved selection.
        self.settings.update(write_stores=["16", "2"])
        page.locator("#paramsBtn").click()
        expect(page.locator("#purchaseStoreCount")).to_have_text("已选 1 / 2 家")
        expect(shops.locator('input[value="1"]')).to_have_count(0)
        expect(shops.locator('input[value="2"]')).to_be_checked()
        expect(shops.locator('input[value="16"]')).not_to_be_checked()
        page.locator("#paramsCancel").click()

        self.settings.update(write_stores=[], purchase_stores=[])
        page.locator("#paramsBtn").click()
        expect(page.locator("#purchaseStoreCount")).to_have_text("已选 0 / 0 家")
        expect(page.locator("#purchaseStoreToggle")).to_be_disabled()
        expect(shops.locator("input")).to_have_count(0)
        expect(page.locator("#feishuReminder")).to_be_disabled()
        page.locator("#paramsClose").click()
        self.settings.update(write_stores=["16"])
        page.locator("#paramsBtn").click()
        expect(page.locator("#purchaseStoreCount")).to_have_text("已选 0 / 1 家")
        expect(page.locator("#feishuReminder")).to_be_enabled()
        self.assertEqual(1, len(self.parameter_saves))
        self.assertEqual([], self.errors)

    def test_amazon_store_refresh_clears_stale_list_and_retries_on_open(self):
        self.open_page("amazon")
        page = self.page
        endpoint = "**/api/daily_replenishment_operation.operation_parameters"
        shops = page.locator("#purchaseStoreList input")
        page.locator("#paramsBtn").click()
        expect(shops).to_have_count(2)
        page.locator("#paramsCancel").click()
        pending = []
        page.route(endpoint, lambda route: pending.append(route), times=1)
        with page.expect_request(endpoint):
            page.locator("#paramsBtn").click()
        expect(page.locator("#paramsSave")).to_be_disabled()
        expect(page.locator("#purchaseStoresAll")).to_be_disabled()
        expect(shops).to_have_count(0)
        pending[0].fulfill(status=500, json={"success": False})
        expect(page.locator("#purchaseStoreCount")).to_contain_text("读取失败")
        expect(page.locator("#paramsSave")).to_be_disabled()
        page.locator("#paramsClose").click()
        self.settings.update(write_stores=["16"])
        page.locator("#paramsBtn").click()
        expect(shops).to_have_count(1)
        expect(shops).to_have_value("16")
        expect(page.locator("#paramsSave")).to_be_enabled()
        self.assertEqual([], self.parameter_saves)
        self.assertEqual([], self.errors)

    def test_amazon_rapid_reopen_keeps_newer_store_permissions(self):
        self.open_page("amazon")
        page = self.page
        expect(page.locator("#paramsSave")).to_be_disabled()
        endpoint = "**/api/daily_replenishment_operation.operation_parameters"
        pending = []
        page.route(endpoint, lambda route: pending.append(route), times=1)
        with page.expect_request(endpoint):
            page.locator("#paramsBtn").click()
        expect(page.locator("#purchaseStoreCount")).to_contain_text("正在读取")
        page.locator("#paramsCancel").click()
        self.settings.update(write_stores=["16"])
        page.locator("#paramsBtn").click()
        shops = page.locator("#purchaseStoreList input")
        expect(shops).to_have_value("16")
        pending[0].fulfill(json=dict(self.settings, write_stores=["1", "2"]))
        page.locator("#paramsSave").click()
        expect(page.locator("#paramsDialog")).to_be_hidden()
        self.assertEqual(["16"], self.parameter_saves[-1]["purchase_stores"])
        self.assertEqual([], self.errors)

    def test_amazon_site_filter_lists_countries_and_keeps_one_row_per_sku(self):
        data = fixture()
        main = data["sheets"]["日常补货"]
        main["columns"] = [*main["columns"], "站点"]
        main["rows"][0].append("3：英国、德国、法国")
        main["rows"][1].append("2：德国、美国")
        self.open_page("amazon", data_override=data)
        self.page.locator("#clearFilters").click()
        expect(self.page.locator("#grid tbody tr[data-index]")).to_have_count(2)
        button = self.page.get_by_role("button", name="筛选站点", exact=True)
        button.scroll_into_view_if_needed()
        button.click()
        pop = self.page.locator(".filter-pop")
        expect(pop.locator('.filter-option[data-v]')).to_have_count(4)
        pop.locator('input[value="法国"]').check()
        pop.locator('[data-apply]').click()
        expect(self.page.locator("tr[data-index]")).to_have_count(1)
        expect(self.page.locator("tr[data-index]")).to_have_attribute("data-index", "0")
        button.click()
        pop.locator('input[value="德国"]').check()
        pop.locator('[data-apply]').click()
        expect(self.page.locator("tr[data-index]")).to_have_count(2)
        self.assertEqual([], self.errors)

    def test_amazon_purchase_stores_preserve_row_identity_and_exclude_unchecked_shops(self):
        data = fixture()
        rows = data['sheets']['日常补货']['rows']
        rows[1][3], rows[1][16] = rows[0][3], 160
        rows.append(list(rows[0]))
        rows[2][1] = "3"  # readable, not writable
        self.open_page("amazon", data_override=data)
        page = self.page
        self.settings["write_stores"] = ["1", "2", *map(str, range(4, 18))]
        page.reload()
        page.get_by_role("button", name="筛选店铺", exact=True).click()
        page.locator('.filter-pop input[value="1"]').check()
        page.locator('.filter-pop [data-apply]').click()
        page.locator("#shippingPlan").click()
        items = page.locator("#purchasePlanBody tr")
        expect(items).to_have_count(1)
        expect(items).to_have_attribute("data-purchase-index", "0")
        page.locator("#purchasePlanCancel").click()

        page.locator("#paramsBtn").click()
        shops = page.locator("#purchaseStoreList")
        expect(shops.locator("input")).to_have_count(16)
        page.locator("#purchaseStoreToggle").click()
        expect(shops.locator('input[value="3"]')).to_have_count(0)
        expect(shops.locator('input[value="1"]')).to_be_checked()
        page.locator("#purchaseStoresAll").click()
        expect(shops.locator("input:checked")).to_have_count(16)
        page.locator("#purchaseStoresFiltered").click()
        expect(shops.locator("input:checked")).to_have_count(1)
        page.locator("#purchaseStoreSearch").fill("999")
        expect(page.locator("#purchaseStoreEmpty")).to_be_visible()
        expect(page.locator("#purchaseStoresAll")).to_be_disabled()
        expect(shops.locator("input:checked")).to_have_count(1)
        page.locator("#purchaseStoreSearch").fill("2")
        expect(page.locator("#purchaseStoreEmpty")).to_be_hidden()
        expect(shops.locator('input[value="1"]')).to_be_hidden()
        page.locator("#purchaseStoresAll").click()
        expect(shops.locator("input:checked")).to_have_count(2)
        page.locator("#purchaseStoresClear").click()
        shops.locator('input[value="2"]').check()
        page.locator("#paramsSave").click()
        expect(page.locator("#paramsDialog")).to_be_hidden()
        self.assertEqual(["2"], self.parameter_saves[-1]["purchase_stores"])
        page.locator("#shippingPlan").click()
        expect(items).to_have_count(1)
        expect(items).to_have_attribute("data-purchase-index", "1")
        page.locator("#purchasePlanCancel").click()
        page.reload()
        page.locator("#paramsBtn").click()
        expect(shops.locator('input[value="2"]')).to_be_checked()
        page.locator("#purchaseStoreToggle").click()
        page.locator("#purchaseStoresAll").click()
        page.locator("#paramsCancel").click()
        page.locator("#shippingPlan").click()
        page.locator("#purchasePlanClearFilters").click()
        expect(items).to_have_count(1)
        expect(items).to_have_attribute("data-purchase-index", "1")
        page.locator("#purchasePlanExport").click()
        expect(page.locator("#purchasePlanStatus")).to_contain_text("已在赛狐保存采购计划")
        self.assertEqual([dict(index=1, store="2", operator="测试运营", sku="TK-001", quantity=160)],
                         self.writes[-1][1]["items"])
        self.assertEqual([], self.errors)

    def test_amazon_confirmation_store_filter_limits_quantity_and_payload(self):
        data = fixture()
        data['sheets']['日常补货']['rows'][1][16] = 160
        self.open_page("amazon", data_override=data)
        page = self.page
        page.locator("#shippingPlan").click()
        expect(page.locator("#purchasePlanBody tr")).to_have_count(2)
        page.locator('[data-purchase-filter-button="store"]').click()
        page.locator('.purchase-filter-pop input[value="2"]').check()
        page.locator('.purchase-filter-pop [data-close]').click()
        expect(page.locator("#purchasePlanSummary")).to_contain_text("最终数量合计 160 件")
        expect(page.locator("#purchasePlanScope")).to_contain_text("2 号店")
        page.locator("#purchasePlanExport").click()
        expect(page.locator("#purchasePlanStatus")).to_contain_text("已在赛狐保存采购计划")
        self.assertEqual(["2"], [item["store"] for item in self.writes[-1][1]["items"]])
        page.locator("#purchasePlanClose").click()
        page.locator("#shippingPlan").click()
        expect(page.locator("#purchasePlanBody tr")).to_have_count(2)
        self.assertEqual([], self.errors)

    def test_amazon_empty_saved_selection_or_failed_load_never_defaults_to_all(self):
        self.open_page("amazon")
        page = self.page
        page.locator("#paramsBtn").click()
        page.locator("#purchaseStoreToggle").click()
        page.locator("#purchaseStoresClear").click()
        page.locator("#purchaseStoreToggle").click()
        expect(page.locator("#purchaseStoreHint")).to_be_visible()
        page.locator("#paramsSave").click()
        expect(page.locator("#paramsDialog")).to_be_hidden()
        self.assertEqual([], self.parameter_saves[-1]["purchase_stores"])
        page.reload()
        page.locator("#shippingPlan").click()
        expect(page.locator("#toast")).to_contain_text("没有可采购的店铺")
        expect(page.locator("#purchasePlanDialog")).to_be_hidden()
        page.route('**/api/daily_replenishment_operation.operation_parameters',
                   lambda route: route.fulfill(status=500, json={"success": False}))
        page.reload()
        page.locator("#shippingPlan").click()
        expect(page.locator("#toast")).to_contain_text("未能读取采购店铺")
        expect(page.locator("#purchasePlanDialog")).to_be_hidden()
        self.assertEqual([], self.writes)
        self.assertEqual([], self.errors)

    def test_amazon_drag_column_over_body_and_restore_order(self):
        self.open_page('amazon')
        page = self.page
        saved = []

        def preferences(route):
            if route.request.method == 'PUT':
                saved.append(route.request.post_data_json)
            route.fulfill(json={'success': True, 'preferences': saved[-1] if saved else None})

        page.route('**/*.table_preferences', preferences)
        headers = page.locator('#grid thead th')
        cells = page.locator('#grid tbody tr[data-index]').first.locator('td')
        grip = headers.nth(2).locator('[title^="拖动调整列顺序"]')
        # Some embedded browsers suppress native HTML drag and drop.
        page.evaluate("document.addEventListener('dragstart', e => e.preventDefault(), true)")
        with page.expect_response(lambda r: r.url.endswith('.table_preferences') and r.request.method == 'PUT'):
            grip.hover()
            page.mouse.down()
            cells.first.hover()
            expect(headers.first).to_have_attribute('data-drop', 'before')
            page.mouse.up()
            expect(headers.first).to_have_attribute('data-col', '2')
            expect(cells.first).to_have_attribute('data-col', '2')
        self.assertEqual(['分类', '运营', '店铺', 'SKU'], saved[-1]['sheets']['日常补货']['order'][:4])
        page.reload()
        expect(headers.first).to_have_attribute('data-col', '2')
        expect(cells.first).to_have_attribute('data-col', '2')
        expect(page.locator('#grid thead th.sorted')).to_have_count(0)
        self.assertEqual([], self.errors)

    def test_amazon_column_grip_cancel_sort_and_keyboard(self):
        self.open_page('amazon')
        page = self.page
        headers = page.locator('#grid thead th')
        grip = headers.first.locator('[title^="拖动调整列顺序"]')
        grip.click()
        expect(page.locator('#grid thead th.sorted')).to_have_count(0)
        grip.hover()
        page.mouse.down()
        headers.nth(2).hover()
        expect(headers.nth(2)).to_have_attribute('data-drop', 'after')
        page.keyboard.press('Escape')
        page.mouse.up()
        expect(page.locator('#grid [data-drop]')).to_have_count(0)
        expect(headers.first).to_have_attribute('data-col', '0')
        grip.press('ArrowRight')
        expect(headers.nth(1)).to_have_attribute('data-col', '0')
        page.keyboard.press('ArrowLeft')
        expect(headers.first).to_have_attribute('data-col', '0')
        headers.first.locator('.th-name').click()
        expect(page.locator('#grid thead th.sorted')).to_have_attribute('data-col', '0')
        self.assertEqual([], self.errors)

    def test_amazon_column_move_before_preferences_arrive(self):
        self.open_page('amazon')
        page = self.page
        held = []
        saved = []

        def preferences(route):
            if route.request.method == 'GET':
                held.append(route)
            else:
                saved.append(route.request.post_data_json)
                route.fulfill(json={'success': True})

        page.route('**/*.table_preferences', preferences)
        with page.expect_request('**/*.table_preferences'):
            page.reload()
        headers = page.locator('#grid thead th')
        headers.nth(2).locator('.column-grip').drag_to(headers.first)
        expect(headers.first).to_have_attribute('data-col', '2')
        previous = {'version': 1, 'sheets': {'日常补货': {'order': ['店铺', '运营'], 'hidden': ['总库存']}}}
        with page.expect_response(lambda r: r.url.endswith('.table_preferences') and r.request.method == 'PUT', timeout=3500):
            held[0].fulfill(json={'success': True, 'preferences': previous})
            expect(headers.first).to_have_attribute('data-col', '2')
        settings = saved[-1]['sheets']['日常补货']
        self.assertEqual('分类', settings['order'][0])
        self.assertEqual(['总库存'], settings['hidden'])
        self.assertEqual([], self.errors)

    def test_table_is_usable_before_chart_library_finishes_loading(self):
        for platform in ('amazon', 'tiktok'):
            with self.subTest(platform=platform):
                data = fixture()
                data['sheets']['近15天销量'] = {
                    'columns': ['SKU', *[f'2026-11-{16+i}' for i in range(15)]],
                    'rows': [['TK-001', *range(15)], ['TK-002', *range(15)]],
                }
                self.open_page(platform, data_override=data, hold_charts=True)
                page = self.page
                expect(page.locator('#grid tbody tr[data-index]').first).to_be_visible()
                expect(page.locator('.sales-spark').first).to_contain_text('图表加载中')
                page.locator('#search').fill('TK-001')
                expect(page.locator('#grid tbody tr[data-index]')).to_have_count(1)
                # Amazon's default order filter already has one row; let the
                # debounced search finish before starting an unrelated edit.
                page.wait_for_timeout(150)
                quantity = page.locator('input[data-qty-row]').first
                quantity.fill('123')
                page.locator('#wrap').evaluate('(wrap) => { wrap.scrollLeft = 0; }')
                self.assertEqual(1, len(self.held_charts))
                self.held_charts[0].fulfill(path=ROOT / 'static/vendor/echarts/echarts.min.js')
                expect(page.locator('.sales-spark canvas').first).to_be_visible()
                expect(page.locator('#search')).to_have_value('TK-001')
                expect(quantity).to_have_value('123')
                expect(quantity).to_be_focused()
                self.assertEqual([], self.errors)
                self.assertEqual([], self.writes)

    def test_amazon_daily_sales_preview_is_ephemeral(self):
        data = fixture()
        main = data['sheets']['日常补货']
        main['columns'] = list(COLUMNS) + ['FBA可售量', '可售量对应的可售天数']
        main['columns'][10] = '待到货'
        main['rows'][0].extend([90, 9])
        main['rows'][1].extend([0, 0])
        self.open_page('amazon', data_override=data)
        page = self.page
        daily = page.locator('[data-daily-row="0"]')
        qty = page.locator('[data-qty-row="0"]')

        def assert_coverage(*expected):
            for col, value in zip((23, 14, 15, 17), expected):
                expect(page.locator(f'#grid tr[data-index="0"] td[data-col="{col}"]')).to_have_text(str(value))

        daily.fill('20')
        expect(daily).to_be_focused()
        expect(page.locator('#dailyTrialNotice')).to_be_visible()
        expect(page.locator('#dailyTrialComparison')).to_contain_text('含待到货 20 → 10 天')
        assert_coverage(4, 8, 10, 20)
        expect(qty).to_have_value('200')
        with page.expect_download() as download:
            page.locator('#exportBtn').click()
        csv = download.value.path().read_text(encoding="utf-8-sig").splitlines()
        fields = csv[0].split(',')
        exported = dict(zip(fields, csv[1].split(',')))
        self.assertEqual("10", exported["日均销量"])
        self.assertEqual("40", exported["订货后可售天数"])
        page.locator('#grid .sku-code').first.click()
        expect(page.locator('#dBody')).to_contain_text('日均销量（试算）')
        expect(page.locator('#dBody .calc tr').last.locator('td').last).to_have_text('20 天')
        page.keyboard.press('Escape')
        qty.fill('300')
        assert_coverage(4, 8, 10, 25)
        expect(page.locator('#dailyTrialComparison')).to_contain_text('订货后 50 → 25 天')
        daily.fill('0')
        assert_coverage('—', '—', '—', '—')
        daily.press('Escape')
        expect(daily).to_have_value('10')
        assert_coverage(9, 15, 20, 50)
        daily.fill('12.5')
        assert_coverage(7, 12, 16, 40)
        page.locator('#resetDailyTrials').click()
        expect(daily).to_have_value('10')
        expect(qty).to_have_value('300')
        daily.fill('25')
        daily.fill('-2')
        daily.press('Tab')
        expect(daily).to_have_value('25')
        page.reload()
        expect(daily).to_have_value('10')
        expect(page.locator('#dailyTrialNotice')).to_be_hidden()
        assert_coverage(9, 15, 20, 40)
        self.assertEqual([], self.writes)
        self.assertEqual([], self.parameter_saves)
        self.assertEqual([], self.errors)

    def test_amazon_sales_reference_range_and_save(self):
        data = fixture()
        self.open_page('amazon', data_override=data)
        page = self.page
        self.settings['sales_reference'] = dict(days=7, max_days=7, end='2026-12-01')
        page.locator('#paramsBtn').click()
        days = page.locator('#salesReferenceDays')
        start = page.locator('#salesReferenceStart')
        expect(days).to_have_value('7')
        expect(days.locator('option')).to_have_count(7)
        expect(start).to_have_attribute('min', '2026-11-25')
        expect(start).to_have_attribute('max', '2026-12-01')
        days.select_option('1')
        expect(start).to_have_value('2026-12-01')
        start.fill('2026-11-24')
        page.locator('#paramsSave').click()
        self.assertFalse(self.parameter_saves)
        start.fill('2026-11-29')
        expect(days).to_have_value('3')
        self.settings.update(recalculated=True, generation=dict(data['generation'], sales_start='2026-11-29'))
        self.settings['sales_reference']['days'] = 3
        data['generation']['sales_start'] = '2026-11-29'
        data['sheets']['日常补货']['rows'][0][12] = 27.5
        page.locator('#paramsSave').click()
        expect(page.locator('#paramsDialog')).to_be_hidden()
        expect(page.locator('[data-daily-row="0"]')).to_have_value('27.5')
        self.assertEqual(3, self.parameter_saves[0]['sales_reference_days'])
        self.assertEqual(30, self.parameter_saves[0]['low_margin_recent_days'])
        page.locator('#paramsBtn').click()
        expect(start).to_have_value('2026-11-29')
        page.set_viewport_size({'width': 375, 'height': 690})
        expect(start).to_be_visible()
        expect(page.locator('#paramsSave')).to_be_in_viewport()
        self.assertTrue(page.locator('.op-params-body').evaluate('el => el.clientWidth >= el.scrollWidth'))
        self.assertEqual([], self.errors)

    def test_order_quantity_updates_coverage_while_typing_and_preserves_focus(self):
        for platform, sales_basis in (('amazon', 10), ('tiktok', 10), ('tiktok', 20)):
            with self.subTest(platform=platform, sales_basis=sales_basis):
                data = fixture()
                main = data['sheets']['日常补货']
                main['columns'] = list(COLUMNS)
                if platform == 'amazon':
                    main['columns'][10] = '待到货'
                    main['columns'].append('FBA可售量')
                    for row in main['rows']:
                        row.append(90)
                if sales_basis == 20:
                    main['comments']['0']['16'] += '\n补货计算日均销量：20.00000000'
                main['rows'][0][17] = 400 / sales_basis
                self.open_page(platform, data_override=data)
                page = self.page
                quantity = page.locator('[data-qty-row="0"]')
                coverage = page.locator('#grid tr[data-index="0"] td[data-col="17"]')
                quantity.fill('300')
                expect(coverage).to_have_text(str(500 // sales_basis))
                expect(quantity).to_be_focused()
                expect(quantity).to_have_class('qty-input dirty')
                quantity.fill('0')
                expect(coverage).to_have_text(str(200 // sales_basis))
                quantity.fill('-1')
                expect(coverage).to_have_text(str(200 // sales_basis))
                quantity.press('Tab')
                expect(quantity).to_have_value('0')
                quantity.fill('200')
                expect(coverage).to_have_text(str(400 // sales_basis))
                expect(quantity).to_have_class('qty-input')
                page.locator('#grid .sku-code').first.click()
                expect(page.locator('#dBody .calc tr').filter(has_text='订货后可售天数').locator('td').last).to_have_text(f'{400 // sales_basis} 天')
                page.keyboard.press('Escape')
                self.assertEqual([], self.errors)
                self.assertEqual([], self.writes)

    def test_order_quantity_with_no_sales_displays_unavailable_coverage(self):
        for platform in ('amazon', 'tiktok'):
            with self.subTest(platform=platform):
                data = fixture()
                main = data['sheets']['日常补货']
                main['rows'][0][9:11] = [0, 0]
                main['rows'][0][12] = 0
                self.open_page(platform, data_override=data)
                self.page.locator('[data-qty-row="0"]').fill('100')
                expect(self.page.locator('#grid tr[data-index="0"] td[data-col="17"]')).to_have_text('—')
                self.assertEqual([], self.errors)
                self.assertEqual([], self.writes)

    def test_amazon_purchase_receipt_shows_plan_numbers_and_reused_result(self):
        self.open_page('amazon')
        page = self.page
        endpoint = '**/api/daily_replenishment_operation.create_sellfox_purchase_plan'
        for reused, numbers in ((False, ['PP-TEST-1', 'PP-TEST-2']), (True, ['PP-TEST-1'])):
            with self.subTest(reused=reused):
                page.locator('#shippingPlan').click()
                page.route(endpoint, lambda route, request, reused=reused, numbers=numbers: route.fulfill(json={
                    'success': True, 'message': '已在赛狐保存采购计划', 'data': numbers,
                    'reused': reused, 'item_count': 1, 'creator': '测试运营', 'warehouse': '青岛仓'}))
                page.locator('#purchasePlanExport').click()
                result = page.locator('#purchasePlanStatus')
                expect(result).to_contain_text('采购计划号：' + '、'.join(numbers))
                expect(result).to_contain_text('仓库：青岛仓')
                expect(result).to_contain_text('采购 → 采购计划')
                if reused:
                    expect(result).to_contain_text('复用已有计划，未新增单据')
                else:
                    expect(result).not_to_contain_text('复用已有计划')
                expect(page.locator('#purchasePlanExport')).to_be_disabled()
                page.locator('#purchasePlanClose').click()
                page.unroute(endpoint)
        self.assertEqual([], self.errors)

    def test_amazon_retries_keep_confirmation_id_and_reopening_starts_new_plan(self):
        self.open_page('amazon')
        page = self.page
        submitted = []
        def create(route):
            submitted.append(route.request.post_data_json)
            if len(submitted) == 1:
                route.fulfill(status=409, json={'success': False, 'message': '结果未确认，请先核对，勿重复创建'})
            else:
                route.fulfill(json={'success': True, 'data': ['PP-TEST'], 'item_count': 1, 'creator': '测试运营'})
        page.route('**/api/daily_replenishment_operation.create_sellfox_purchase_plan', create)
        page.locator('#shippingPlan').click()
        page.locator('#purchasePlanExport').click()
        expect(page.locator('#purchasePlanStatus')).to_contain_text('勿重复创建')
        page.locator('#purchasePlanExport').click()
        expect(page.locator('#purchasePlanExport')).to_be_disabled()
        page.locator('#purchasePlanClose').click()
        page.locator('#shippingPlan').click()
        page.locator('#purchasePlanExport').click()
        expect(page.locator('#purchasePlanExport')).to_be_disabled()
        self.assertEqual(3, len(submitted))
        self.assertEqual(submitted[0], submitted[1])
        self.assertNotEqual(submitted[1]['request_id'], submitted[2]['request_id'])
        self.assertEqual(4, UUID(submitted[2]['request_id']).version)
        self.assertEqual([], self.errors)

    def test_status_filter_excludes_unchecked_clearance_even_with_other_matching_tags(self):
        for platform in ('amazon', 'tiktok', 'walmart'):
            with self.subTest(platform=platform):
                data = fixture()
                main = data['sheets']['日常补货']
                base = main['rows'][0]
                main['rows'] = [list(base) for _ in range(4)]
                for index, row in enumerate(main['rows']):
                    row[3] = f'SKU-{index}'
                    if index >= 2:
                        row[15], row[16] = 60, 0
                main['styles'] = {
                    '0': {'3': ['mark-clearance', 'mark-ocean']},
                    '1': {'3': ['mark-ocean']},
                    '2': {'3': ['mark-clearance']},
                }
                self.open_page(platform, data_override=data)
                page = self.page
                if platform != 'walmart':
                    page.locator('#clearFilters').click()
                rows = page.locator('#grid tbody tr[data-index]')
                expect(rows).to_have_count(4)
                status_filter = page.get_by_role('button', name='筛选状态', exact=True)
                pop = page.locator('.filter-pop')

                status_filter.click()
                pop.locator('[data-select-all]').click()
                pop.locator('input[value="清货"]').uncheck()
                pop.locator('[data-apply]').click()
                expect(rows).to_have_count(2)
                self.assertEqual(['1', '3'], rows.evaluate_all('items => items.map(item => item.dataset.index)'))
                expect(rows.locator('.sku-status').get_by_text('清货', exact=True)).to_have_count(0)

                status_filter.click()
                pop.locator('input[value="清货"]').check()
                pop.locator('[data-apply]').click()
                expect(rows).to_have_count(4)

                # Other status selections still match multi-tag SKUs; selecting
                # clearance itself must include both single- and multi-tag rows.
                for label, expected in [('低库存', ['1']), ('清货', ['0', '2'])]:
                    status_filter.click()
                    pop.locator('[data-clear]').click()
                    pop.locator(f'input[value="{label}"]').check()
                    pop.locator('[data-apply]').click()
                    expect(rows).to_have_count(len(expected))
                    self.assertEqual(expected, rows.evaluate_all('items => items.map(item => item.dataset.index)'))

                status_filter.click()
                pop.locator('[data-clear]').click()
                pop.locator('[data-apply]').click()
                expect(rows).to_have_count(4)
                self.assertEqual([], self.errors)

    def test_status_legend_matches_visible_labels_and_scrolls_on_mobile(self):
        for platform in ('amazon', 'walmart'):
            with self.subTest(platform=platform):
                data = fixture()
                tags = ['mark-ocean', 'mark-new-local', 'mark-expedite']
                if platform == 'amazon':
                    tags += ['mark-half-finished', 'mark-overdue', 'mark-reduced-order',
                             'mark-low-inventory-fee', 'mark-new-product', 'mark-variation',
                             'mark-surge', 'mark-recent-sales', 'mark-only-local',
                             'mark-shipping-transit', 'mark-recent-plan']
                data['sheets']['日常补货']['styles'] = {'0': {'3': tags}, '1': {'3': ['mark-clearance']}}
                self.page.set_viewport_size({'width': 1440, 'height': 1000})
                self.open_page(platform, data_override=data)
                visible = self.page.locator('#grid td.status-cell .sku-status')
                rendered = visible.evaluate_all('items => items.map(item => ({text: item.textContent, color: getComputedStyle(item).color, background: getComputedStyle(item).backgroundColor}))')
                self.page.locator('#legendTopButton').click()
                dialog = self.page.locator('#legendDialog')
                expect(dialog).to_be_visible()
                self.assertEqual(self.page.locator('#toneToggle, #legendSnapshotContext, .legend-intro').count(), 0)
                for item in rendered:
                    sample = dialog.locator('.legend-status .sku-status').get_by_text(item['text'], exact=True)
                    # The sample itself can be selected without relying on a parent role.
                    if sample.count() == 0:
                        sample = dialog.locator('.legend-status .sku-status').filter(has_text=item['text'])
                    self.assertEqual(sample.count(), 1, item['text'])
                    colors = sample.evaluate('item => ({color:getComputedStyle(item).color,background:getComputedStyle(item).backgroundColor})')
                    self.assertEqual(colors, {'color': item['color'], 'background': item['background']})
                expect(dialog.locator('[data-legend-key="order"]')).to_contain_text('本行当前“订货量”')
                expect(dialog.locator('[data-legend-key="low-stock"]')).to_contain_text('FBA 可售天数 ≤ 30')
                if platform == 'amazon':
                    expect(dialog.locator('[data-legend-key="mark-recent-sales"]')).to_contain_text('首次付款日期在近 15 天内')
                    expect(dialog.locator('[data-legend-key="mark-recent-plan"]')).to_contain_text('按自然日判断')
                else:
                    self.assertEqual(dialog.locator('[data-legend-key="mark-recent-plan"]').count(), 0)
                    expect(dialog.locator('[data-legend-key="pending-arrival"]')).to_contain_text('数量 > 0')
                dialog.screenshot(path=str(OUTPUT / f'legend-{platform}-desktop.png'))
                self.page.set_viewport_size({'width': 390, 'height': 844})
                rect = dialog.bounding_box()
                self.assertGreaterEqual(rect['x'], 0)
                self.assertGreaterEqual(rect['y'], 0)
                self.assertLessEqual(rect['x'] + rect['width'], 390)
                self.assertLessEqual(rect['y'] + rect['height'], 844)
                dialog.locator('.legend-item').last.scroll_into_view_if_needed()
                expect(dialog.locator('.legend-item').last).to_be_visible()
                self.assertTrue(dialog.locator('.legend-list').evaluate('list => list.scrollHeight > list.clientHeight'))
                dialog.screenshot(path=str(OUTPUT / f'legend-{platform}-mobile.png'))
                self.page.locator('#legendClose').click()
                expect(dialog).not_to_be_visible()
                self.assertEqual([], self.errors)
                self.assertEqual([], self.writes)

    def test_sea_recommendation_evidence_and_selection(self):
        data = fixture()
        data['available_sheets'] = ['日常补货', '推荐海运', '近15天销量']
        data['sheets']['推荐海运'] = {'columns': ['SKU', '日均销量'], 'rows': [['TK-001', 40], ['TK-002', 21], ['MISSING', 50]]}
        data['sheets']['近15天销量'] = {
            'columns': ['SKU', *[f'2026-11-{16+i}' for i in range(15)]],
            'rows': [['TK-001', 9999, *([10]*7), *([20]*7)], ['TK-002', *([0]*15)]],
        }
        self.open_page('amazon', data_override=data, lazy_sheets=True)
        page = self.page
        page.set_default_timeout(10000)
        page.locator('[data-name="日常补货"]').click()
        page.locator('#seaRecommendation').click()
        rows = page.locator('.sea-recommendation-row')
        expect(rows).to_have_count(3)
        expect(rows.nth(0)).to_contain_text('周环比 +100%')
        expect(rows.nth(0)).to_contain_text('日均 40 > 20 件')
        expect(rows.nth(0)).to_contain_text('尚未加入海运计划')
        expect(rows.nth(0)).to_contain_text('测试运营')
        expect(rows.nth(0).locator('svg.sea-spark')).to_be_visible()
        expect(rows.nth(1)).to_contain_text('周环比持平')
        expect(rows.nth(2)).to_contain_text('暂无逐日销量')
        expect(rows.nth(2)).to_contain_text('暂无周环比')
        expect(page.locator('#seaRecommendationOverview')).to_contain_text('1 个待补齐')
        expect(page.locator('#seaRecommendationAdd')).to_be_disabled()
        rows.nth(0).locator('input').check()
        expect(page.locator('#seaRecommendationAdd')).to_have_text('加入海运（1）')
        page.locator('#seaRecommendationSelectAll').click()
        expect(page.locator('#seaRecommendationOverview')).to_contain_text('已选 3 个')
        page.locator('#seaRecommendationSelectAll').click()
        expect(page.locator('#seaRecommendationAdd')).to_be_disabled()
        page.screenshot(path=str(OUTPUT / 'sea-recommendations-desktop.png'), full_page=True)
        page.set_viewport_size({'width': 390, 'height': 844})
        rect = rows.nth(0).bounding_box()
        self.assertGreaterEqual(rect['x'], 0)
        self.assertLessEqual(rect['x'] + rect['width'], 390)
        self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
        page.screenshot(path=str(OUTPUT / 'sea-recommendations-mobile.png'), full_page=True)
        self.assertEqual([], self.errors)
        self.assertEqual([], self.writes)
        page.set_viewport_size({'width': 1440, 'height': 1000})
        rows.nth(0).locator('input').check()
        page.locator('#seaRecommendationAdd').click()
        expect(rows).to_have_count(2)
        expect(page.locator('#seaRecommendationOverview')).to_contain_text('已选 0 个')
        self.assertEqual([('/api/daily_replenishment_operation.sea_shipping_recommendations', {'skus': ['TK-001']})], self.writes)

    def test_sea_recommendation_read_only_and_legacy_snapshot(self):
        data = fixture()
        data['sheets']['推荐海运'] = {'columns': ['SKU', '日均销量'], 'rows': [['TK-001', 40]]}
        self.open_page('amazon', writable=False, data_override=data)
        self.page.set_default_timeout(10000)
        self.page.locator('[data-name="日常补货"]').click()
        self.page.locator('#seaRecommendation').click()
        expect(self.page.locator('.sea-recommendation-row')).to_contain_text('暂无逐日销量')
        expect(self.page.locator('.sea-recommendation-row input')).to_be_disabled()
        expect(self.page.locator('#seaRecommendationSelectAll')).to_be_disabled()
        expect(self.page.locator('#seaRecommendationAdd')).to_have_text('只读权限')
        self.assertEqual([], self.errors)
        self.assertEqual([], self.writes)

    def test_shipping_p90_loads_on_open_and_retries_without_stale_data(self):
        self.open_page('amazon')
        page = self.page
        pending = []
        page.route('**/api/daily_replenishment_operation.shipping_p90', lambda route: pending.append(route))
        dialog = page.locator('#shippingP90Dialog')
        self.assertEqual([], pending)
        page.locator('#shippingP90Button').click()
        expect(dialog).to_contain_text('正在读取最近60天运输记录')
        expect(page.locator('#shippingP90Country')).to_be_disabled()
        self.assertEqual(1, len(pending))
        pending.pop().fulfill(json={'success': True, 'reference': REFERENCE})
        expect(page.locator('#shippingP90Rows tr')).to_have_count(len(REFERENCE['routes']))
        page.locator('#shippingP90Close').click()
        page.locator('#shippingP90Button').click()
        expect(page.locator('#shippingP90Rows tr')).to_have_count(0)
        pending.pop().fulfill(status=503, json={'success': False})
        expect(dialog).to_contain_text('暂时无法读取')
        expect(page.locator('#shippingP90Period')).to_have_text('')
        page.locator('#shippingP90Close').click()
        page.locator('#shippingP90Button').click()
        empty = dict(REFERENCE, routes=[])
        pending.pop().fulfill(json={'success': True, 'reference': empty})
        expect(dialog).to_contain_text('最近60天暂无符合条件的已签收货件')
        expect(page.locator('#shippingP90Country')).to_be_enabled()
        self.assertEqual([], self.errors)

    def test_shipping_p90_reference_across_platforms(self):
        for platform in ('amazon', 'tiktok', 'walmart'):
            for writable in (True, False):
                with self.subTest(platform=platform, writable=writable):
                    self.open_page(platform, writable=writable)
                    page = self.page
                    page.locator('#shippingP90Button').click()
                    dialog = page.locator('#shippingP90Dialog')
                    expect(dialog).to_be_visible()
                    expect(page.locator('#shippingP90Rows tr')).to_have_count(len(REFERENCE['routes']))
                    expect(dialog).to_contain_text('2026-10-10 至 2026-12-08')
                    expect(dialog).to_contain_text('最近60天')
                    page.locator('#shippingP90Country').select_option('美国')
                    page.locator('#shippingP90Search').fill('海运')
                    expect(page.locator('#shippingP90Rows tr')).to_have_count(2)
                    expect(page.locator('#shippingP90Rows')).to_contain_text('32 天')
                    expect(page.locator('#shippingP90Rows')).to_contain_text('样本不足')
                    page.locator('#shippingP90Search').fill('不存在的线路')
                    expect(page.locator('#shippingP90Empty')).to_be_visible()
                    page.locator('#shippingP90Search').fill('')
                    page.set_viewport_size({'width': 390, 'height': 844})
                    rect = dialog.bounding_box()
                    self.assertGreaterEqual(rect['x'], 0)
                    self.assertLessEqual(rect['x'] + rect['width'], 391)
                    self.assertLessEqual(rect['height'], 844)
                    self.assertGreaterEqual(rect['y'], 64)  # Keep clear of the outer iframe platform switch.
                    self.assertLessEqual(rect['y'] + rect['height'], 845)
                    page.keyboard.press('Escape')
                    expect(dialog).not_to_be_visible()
                    expect(page.locator('#shippingP90Button')).to_be_focused()
                    page.locator('#shippingP90Button').click()
                    page.locator('#shippingP90Close').click()
                    expect(dialog).not_to_be_visible()
                    page.set_viewport_size({'width': 1440, 'height': 1000})
        self.assertEqual([], self.errors)
        self.assertEqual([], self.writes)

    def test_tiktok_overseas_shipping_trial_and_export(self):
        from tests.test_tiktok_overseas_shipping import dataset
        data = fixture()
        data["generation"].update(generated_at="test-day", recent_days=7)
        data["snapshot"].update(client_cache_prefix="tk:trial:")
        shipping = data["sheets"]["海外仓发货"] = dataset()["sheets"]["海外仓发货"]
        for row in shipping["rows"]:
            row[2] = 1
        self.open_page(data_override=data)
        page = self.page
        page.locator('[data-name="海外仓发货"]').click()
        expect(page.locator('#activeSheetName')).to_have_text("海外仓发货")
        expect(page.locator('#grid th')).to_have_count(18)
        expect(page.locator('#grid [data-ship-row]')).to_have_count(4)
        expect(page.locator('#shippingPlan')).to_be_hidden()
        expect(page.locator('#exportShipping')).to_be_disabled()

        def cell(row, col):
            return page.locator(f'#grid tr[data-index="{row}"] td[data-col="{col}"]')

        self.assertIn("ship-needed", cell(0, 11).get_attribute("class").split())
        expect(cell(0, 17)).to_have_attribute("data-tip", "001-030：3\n091-120：2")
        page.locator('[data-ship-row="0"]').fill("10")
        page.locator('[data-ship-row="3"]').fill("5")
        expect(cell(0, 6)).to_have_text("35")
        expect(cell(0, 13)).to_have_text("10")
        expect(cell(4, 13)).to_have_text("11")
        page.locator('#excludeSamples').check()
        expect(cell(0, 8)).to_have_text("7")
        expect(cell(0, 13)).to_have_text("20")
        expect(cell(4, 13)).to_have_text("17")
        page.locator('#search').fill('美西')
        expect(page.locator('#grid tr[data-index]')).to_have_count(1)
        page.locator('[data-ship-row="1"]').fill("40")
        expect(cell(1, 6)).to_have_text("-5")
        expect(page.locator('.ship-short')).to_have_count(2)
        page.locator('[data-ship-row="1"]').fill("")
        page.locator('[data-name="日常补货"]').click()
        expect(page.locator('#shippingPlan')).to_be_visible()
        expect(page.locator('[data-qty-row="0"]')).to_have_value("200")
        page.reload()
        page.locator('[data-name="海外仓发货"]').click()
        expect(page.locator('[data-ship-row="0"]')).to_have_value("10")
        expect(page.locator('#excludeSamples')).to_be_checked()
        expect(cell(4, 6)).to_have_text("35")
        requests = []

        def export(route):
            requests.append(route.request.post_data_json)
            route.fulfill(content_type="application/zip", body=b"test")

        page.route("**/overseas-templates", export)
        page.once('dialog', lambda dialog: dialog.accept())
        with page.expect_download() as download:
            page.locator('#exportShipping').click()
        self.assertTrue(download.value.suggested_filename.endswith(".zip"))
        self.assertEqual([("美东", 10), ("FBT-UK", 5)], [(i["warehouse"], i["quantity"]) for i in requests[0]["items"]])
        page.set_viewport_size({"width": 390, "height": 900})
        self.assertTrue(page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
        self.assertTrue(page.locator('#tabs').evaluate('t => [...t.children].every(e => e.clientWidth >= e.firstElementChild.offsetWidth)'))
        self.assertFalse(self.errors)

    def test_tiktok_overseas_shipping_read_only(self):
        from tests.test_tiktok_overseas_shipping import dataset
        data = fixture()
        data["sheets"]["海外仓发货"] = dataset()["sheets"]["海外仓发货"]
        self.open_page(data_override=data, writable=False)
        self.page.locator('[data-name="海外仓发货"]').click()
        expect(self.page.locator('#grid tr[data-index]')).to_have_count(5)
        expect(self.page.locator('[data-ship-row],#exportShipping')).to_have_count(0)
        self.assertFalse(self.errors)

    def test_tiktok_legacy_snapshot_offers_shipping_tab(self):
        self.open_page()
        self.page.locator('[data-name="海外仓发货"]').click()
        expect(self.page.locator('#grid')).to_contain_text("当前快照尚未包含海外仓发货")
        expect(self.page.locator('#refresh')).to_be_visible()
        self.assertFalse(self.errors)

    def test_tiktok_workflow_and_responsive_layout(self):
        self.open_page()
        page = self.page
        expect(page.locator('[data-quick="order"]')).to_have_class('chip active')
        expect(page.locator('#grid tbody tr[data-index]')).to_have_count(1)
        expect(page.locator('.sales-spark canvas').first).to_be_visible()
        page.locator('.sales-spark').first.focus()
        page.keyboard.press('ArrowLeft')
        expect(page.locator('.sales-echarts-tooltip').first).to_be_visible()
        page.locator('[data-name="日常补货"]').click()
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
        expect(page.locator('.annotation-raw')).to_have_text('到货时效：7天，3次')
        page.keyboard.press('Escape')
        expect(page.locator('#drawer')).to_be_hidden()
        page.locator('#paramsBtn').click()
        expect(page.locator('#targetDaysA')).to_have_value('65')
        expect(page.locator('#targetDaysU')).to_have_value('45')
        page.locator('#targetDaysA').fill('80')
        page.locator('#targetDaysD').fill('60')
        page.locator('#recentDays').fill('14')
        page.locator('#paramsSave').click()
        expect(page.locator('#paramsDialog')).to_be_hidden()
        saved = self.writes[-1][1]
        self.assertEqual({'target_a': 80, 'target_b': 55, 'target_c': 50, 'target_d': 60, 'target_u': 45}, saved)
        page.locator('#paramsBtn').click()
        page.locator('#recentDays').fill('21')
        page.locator('#targetDaysA').fill('90')
        page.locator('#paramsCancel').click()
        expect(page.locator('#recentDays')).to_have_value('14')
        expect(page.locator('#targetDaysA')).to_have_value('80')
        page.locator('[data-qty-row="0"]').fill('240')
        page.locator('[data-qty-row="0"]').press('Tab')
        page.locator('#shippingPlan').click()
        expect(page.locator('#purchasePlanDialog')).to_be_visible()
        self.assertEqual(self.writes[-1][1]['changes'][0]['quantity'], 240)
        with page.expect_download():
            page.locator('#purchasePlanTemplate').click()
        self.assertTrue(any(path.endswith('.purchase_plan') for path, _ in self.writes))
        expect(page.locator('#purchasePlanDialog')).to_be_visible()
        page.locator('#purchasePlanExport').click()
        expect(page.locator('#purchasePlanStatus')).to_contain_text('已在赛狐保存采购计划')
        expect(page.locator('#purchasePlanExport')).to_be_disabled()
        self.assertTrue(any(path.endswith('.create_sellfox_purchase_plan') for path, _ in self.writes))
        page.locator('#purchasePlanClose').click()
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
        self.assertIn('name="target_a"\r\n\r\n80\r\n', self.writes[-1][1])
        self.assertIn('name="target_d"\r\n\r\n60\r\n', self.writes[-1][1])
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

    def test_tiktok_targets_restore_and_failed_save_keeps_dialog_open(self):
        self.open_page(purchase_targets={'target_a': 85, 'target_u': 60})
        page = self.page
        page.locator('#paramsBtn').click()
        expect(page.locator('#targetDaysA')).to_have_value('85')
        expect(page.locator('#targetDaysU')).to_have_value('60')
        page.locator('#targetDaysA').fill('95')
        page.route('**/api/daily_replenishment_tiktok.purchase_parameters', lambda route: route.fulfill(
            status=500, json={'success': False, 'message': '测试保存失败'}))
        page.locator('#paramsSave').click()
        expect(page.locator('#paramsSave')).to_be_enabled()
        expect(page.locator('#paramsDialog')).to_be_visible()
        expect(page.locator('#targetDaysA')).to_have_value('95')
        page.locator('#paramsCancel').click()
        expect(page.locator('#targetDaysA')).to_have_value('85')
        self.assertEqual([], self.errors)

    def test_tiktok_sellfox_confirmation_and_uncertain_result(self):
        self.open_page()
        page = self.page
        expect(page.locator('#shippingPlan')).to_have_text('在赛狐创建采购计划')
        page.locator('#shippingPlan').click()
        page.locator('[data-purchase-quantity]').fill('345')
        endpoint = '**/api/daily_replenishment_tiktok.create_sellfox_purchase_plan'
        page.route(endpoint, lambda route: route.fulfill(status=409, json={
            'success': False, 'uncertain': True, 'message': '创建结果未确认，请先到赛狐核对，勿重复创建。'}))
        page.locator('#purchasePlanExport').click()
        expect(page.locator('#purchasePlanStatus')).to_contain_text('勿重复创建')
        page.unroute(endpoint)
        page.locator('#purchasePlanExport').click()
        expect(page.locator('#purchasePlanStatus')).to_contain_text('创建人：测试运营')
        expect(page.locator('#purchasePlanExport')).to_be_disabled()
        submitted = next(body for path, body in self.writes if path.endswith('.create_sellfox_purchase_plan'))
        self.assertEqual(345, submitted['items'][0]['quantity'])
        self.assertEqual('TK-001', submitted['items'][0]['sku'])
        for width in (1440, 390):
            page.set_viewport_size({'width': width, 'height': 1000})
            expect(page.locator('#purchasePlanTemplate')).to_be_visible()
            expect(page.locator('#purchasePlanExport')).to_be_visible()
            page.screenshot(path=OUTPUT / f'tiktok-sellfox-{width}.png')
        self.assertEqual([], self.errors)

    def test_slow_moving_readonly_is_independent_from_workbooks(self):
        data = {
            'success': True, 'dates': [f'2026-12-{i}' for i in range(14, 28)],
            'stores': [
                dict(store='1', owner='运营甲', name='一店', inventory=500, trend=[60] * 13 + [110], total=5, slow_count=2),
                dict(store='2', owner='运营乙', name='二店', inventory=1000, trend=[220] * 13 + [190], total=5, slow_count=1),
            ],
            'items': [
                dict(store='1', sku='SKU-1', title='测试款', grade='A', inventory=200, trend=[50] * 13 + [80]),
                dict(store='1', sku='=1+2', title='<img src=x>', grade='B', inventory=100, trend=[0] * 13 + [30]),
                dict(store='1', sku='SKU-3', title='已消除款', grade='C', inventory=50, trend=[10] * 13 + [0]),
                dict(store='2', sku='SKU-1', title='同款', grade='A', inventory=400, trend=[220] * 13 + [190]),
                dict(store='2', sku='SKU-4', title='正常商品', grade='B', inventory=200, trend=[0] * 14),
            ],
        }
        for row, average, cost in zip(data['stores'], (420, 900), (210, 300)):
            day = dict(average=average, cost=cost, ratio=average / cost)
            row.update(**day, ratio_history=[day] * 14)
        page = self.page
        for platform, endpoint in [('amazon', 'operation'), ('tiktok', 'tiktok')]:
            self.open_page(platform=platform, empty=True, writable=False)
            expect(page.locator('#grid')).to_contain_text('尚未生成')
            calls = []

            def handle(route):
                calls.append(route.request.url)
                if 'view=sales' in route.request.url:
                    route.fulfill(json=dict(success=True, date='2026-12-27', sales=[['1', 'SKU-1', 2, 8]]))
                elif 'view=ratios' in route.request.url:
                    route.fulfill(json=dict(success=True, date='2026-12-27', ratios=[
                        ['1', 'SKU-1', 180, 60], ['1', '=1+2', 120, 20], ['2', 'SKU-1', 150, 0], ['2', 'SKU-4', 200, 25],
                    ]))
                elif len(calls) == 1:
                    route.fulfill(status=503, json={'success': False})
                else:
                    route.fulfill(json=data)

            page.route(f'**/api/daily_replenishment_{endpoint}.slow_moving*', handle)
            page.locator('#slowMovingTab').click()
            expect(page.locator('#slowStatus')).to_contain_text('失败')
            page.locator('#slowReload').click()
            expect(page.locator('#slowMetrics')).to_contain_text('20.00%')
            expect(page.locator('#slowMetrics')).to_contain_text('2.59 倍')
            page.locator('[data-chart="ratio"]').click()
            expect(page.locator('#slowPoint')).to_contain_text('2.59 倍')
            expect(page.locator('#slowBody tr')).to_have_count(3)
            expect(page.locator('#slowBody img')).to_have_count(0)
            expect(page.locator('#slowBody tr').first).to_contain_text('190.00')
            page.locator('[data-filter="all"]').click()
            page.locator('[data-sort="ratio"]').click()
            expect(page.locator('#slowBody tr').first).to_contain_text('SKU-4')
            expect(page.locator('#slowBody tr').first).to_contain_text('8.00 倍')
            expect(page.locator('#slowBody tr').filter(has_text='同款').locator('.sm-ratio')).to_have_text('—')
            page.locator('[data-filter="zero"]').click()
            expect(page.locator('#slowBody tr')).to_have_count(2)
            page.locator('[data-filter="new"]').click()
            with page.expect_download() as download:
                page.locator('#slowExport').click()
            csv = Path(download.value.path()).read_text(encoding='utf-8-sig')
            self.assertIn("'=1+2", csv)
            self.assertIn('30 天存销比（倍）', csv)
            self.assertIn('6.00', csv)
            self.assertNotIn('SKU-1', csv)
            page.locator('[data-filter="cleared"]').click()
            expect(page.locator('#slowBody')).to_contain_text('SKU-3')
            page.locator('[data-mode="stores"]').click()
            expect(page.locator('#slowBody tr').first).to_contain_text('3.00 倍')
            page.locator('#slowBody [data-store="1"]').click()
            expect(page.locator('#slowMetrics')).to_contain_text('22.00%')
            expect(page.locator('#slowMetrics')).to_contain_text('2.00 倍')
            page.locator('#slowSearch').fill('测试款')
            expect(page.locator('#slowBody tr')).to_have_count(1)
            page.set_viewport_size({'width': 390, 'height': 820})
            self.assertTrue(page.evaluate('document.body.scrollWidth <= window.innerWidth'))
            page.locator('#slowBack').click()
            expect(page.locator('#grid')).to_be_visible()
            expect(page.locator('#grid')).to_contain_text('尚未生成')
            page.set_viewport_size({'width': 1440, 'height': 1000})
            self.assertEqual(4, len(calls))
        self.assertEqual([], self.errors)
        self.assertEqual([], self.writes)

    def test_readonly_and_empty_states(self):
        self.open_page(writable=False, empty=True)
        expect(self.page.locator('#grid')).to_contain_text('尚未生成')
        expect(self.page.locator('#refresh')).to_have_count(0)
        expect(self.page.locator('#shippingPlan')).to_have_count(0)
        self.assertEqual([], self.errors)

    def test_amazon_sync_updates_open_page_but_keeps_unsaved_edits(self):
        data = fixture()
        self.open_page(platform='amazon', data_override=data)
        page = self.page
        quantity = page.locator('#grid [data-qty-row="0"]').first
        expect(quantity).to_have_value("200")
        def latest_version(route):
            route.fulfill(json={"version": data["generation"]["sellfox_quantity_version"]})
        page.route('**/api/daily_replenishment_operation.sellfox_quantity_version', latest_version)
        data["generation"]["sellfox_quantity_version"] = 1
        data["sheets"]["日常补货"]["rows"][0][16:18] = [350, 55]
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(quantity).to_have_value("350")
        quantity.fill("410")
        quantity.blur()
        data["generation"]["sellfox_quantity_version"] = 2
        data["sheets"]["日常补货"]["rows"][0][16:18] = [450, 65]
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        page.wait_for_timeout(200)
        expect(quantity).to_have_value("410")
        self.assertEqual([], self.writes)
        self.assertEqual([], self.errors)

    def test_amazon_shared_styles_remain_usable(self):
        self.open_page(platform='amazon')
        expect(self.page.locator('.replenishment-brand-mark')).to_be_visible()
        self.assertGreater(self.page.locator('.replenishment-brand-mark').evaluate('(el) => el.naturalWidth'), 0)
        self.assertEqual('64px', self.page.locator('.topbar').evaluate('(el) => getComputedStyle(el).minHeight'))
        self.page.screenshot(path=OUTPUT / 'amazon-desktop.png', full_page=True)
        self.assertEqual([], self.errors)


if __name__ == '__main__':
    unittest.main()
