import tempfile
import unittest
from unittest.mock import Mock, patch

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment

import app as site
import daily_replenishment_operation as amazon
import daily_replenishment_tiktok as tiktok


URL = '/api/ai/daily-replenishment-tiktok/purchase-plan/create'
CREATE_ONCE = tiktok.sellfox_purchase.create_once


class TikTokSellfoxPurchaseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.access = {'read_stores': {'601', '602'}, 'write_stores': {'601'},
                       'visible_skus': {'TK-A', 'TK-READ', 'TK-LOW'}, 'can_write': True}
        patches = [
            patch.dict(site.app.config, TESTING=True, DAILY_REPLENISHMENT_TIKTOK_OUTPUT_DIR=directory.name),
            patch.object(site.permission_manager, 'check_user_permission', return_value=(True, 'test')),
            patch.object(tiktok, 'scoped_query_executor', return_value=(None, self.access)),
            patch.object(amazon, '_purchase_plan_sku_map', return_value={'TK-A': 'BUY-A'}),
            patch.object(amazon, '_purchase_plan_notes', return_value={'BUY-A': '包装要求'}),
            patch.object(tiktok.purchase_audit, '_start'),
            patch.object(tiktok.purchase_audit, '_write_result'),
            patch.object(tiktok.sellfox_purchase, 'create_once', return_value=({'planNo': 'TEST'}, False)),
        ]
        mocks = [item.start() for item in patches]
        for item in patches:
            self.addCleanup(item.stop)
        self.permission, self.audit_start, self.audit_finish, self.create = mocks[1], mocks[-3], mocks[-2], mocks[-1]
        self.client = site.app.test_client()
        with self.client.session_transaction() as session:
            session['feishu_user_id'] = 'dev_TK_PURCHASE'
            session['feishu_user_name'] = '测试采购'
        with site.app.app_context():
            self.shared = tiktok.get_snapshot_path(user_name='shared-fixture')
        self.shared.parent.mkdir(parents=True)
        book = Workbook()
        sheet = book.active
        sheet.title = tiktok.MAIN_SHEET
        sheet.append(['运营', '店铺', '分类', 'SKU', '总库存', '采购在途', '日均销量', '订货量', '订货后可售天数'])
        for row in [('其他', '999', 'D', 'HIDDEN', 100, 0, 10, 100, 20),
                    ('实际运营', '601', 'D', 'TK-A', 100, 50, 10, 120, 27),
                    ('只读运营', '602', 'D', 'TK-READ', 100, 0, 10, 120, 22),
                    ('实际运营', '601', 'D', 'TK-LOW', 100, 0, 10, 10, 11)]:
            sheet.append(row)
        book.save(self.shared)
        book.close()
        self.original = self.shared.read_bytes()

    def post(self, items=None, **fields):
        return self.client.post(URL, json={'items': items if items is not None else [{'index': 0, 'quantity': 321}], **fields})

    def test_creates_draft_from_scoped_snapshot_with_server_identity_and_mapping(self):
        response = self.post([{'index': 0, 'quantity': 321, 'sku': 'TK-A', 'store': '601', 'operator': '实际运营'}],
                             userName='伪造用户', warehouseName='伪造仓库', operationType=1)
        self.assertEqual(200, response.status_code, response.get_json())
        payload, ledger = self.create.call_args.args
        self.assertEqual('测试采购', payload['userName'])
        self.assertEqual('青岛仓', payload['warehouseName'])
        self.assertEqual(0, payload['operationType'])
        self.assertIn('TikTok', payload['note'])
        self.assertEqual('BUY-A', payload['items'][0]['sku'])
        self.assertEqual(321, payload['items'][0]['planNum'])
        for text in ('成品SKU：TK-A', '包装要求', '店铺编号：601', '运营：实际运营'):
            self.assertIn(text, payload['items'][0]['note'])
        self.assertEqual('sellfox_requests.sqlite', ledger.name)
        self.assertEqual('TK补货', self.audit_start.call_args.args[1])
        audit_item = self.audit_start.call_args.args[5][0]
        self.assertEqual(('TK-A', 'BUY-A', 321), (audit_item['source_sku'], audit_item['sku'], audit_item['quantity']))
        self.assertEqual('success', self.audit_finish.call_args.args[0]['status'])
        self.assertEqual(self.original, self.shared.read_bytes())
        with site.app.app_context():
            personal = tiktok.get_snapshot_path(user_name='测试采购')
            main = tiktok.load_snapshot(personal)['sheets'][tiktok.MAIN_SHEET]
        self.assertEqual(321, main['rows'][1][7])
        self.assertEqual(47.1, main['rows'][1][8])
        self.assertEqual(100, main['rows'][0][7])
        self.assertEqual('测试采购', response.get_json()['creator'])

    def test_manual_quantity_uses_replenishment_sales_basis_and_handles_no_sales(self):
        self.enterContext(site.app.app_context())
        book = load_workbook(self.shared)
        book[tiktok.MAIN_SHEET]['H3'].comment = Comment('补货计算日均销量：20.00000000', 'test')
        book.save(self.shared)
        book.close()
        tiktok._save_quantity_changes(self.shared, self.access, [{'index': 0, 'quantity': 350}])
        main = tiktok.load_snapshot(self.shared)['sheets'][tiktok.MAIN_SHEET]
        self.assertEqual((350, 25), tuple(main['rows'][1][7:9]))

        book = load_workbook(self.shared)
        sheet = book[tiktok.MAIN_SHEET]
        for column in ('E', 'F', 'G'):
            sheet[f'{column}3'] = 0
        sheet['H3'].comment = None
        book.save(self.shared)
        book.close()
        for quantity, expected in ((100, 999), (0, 0)):
            tiktok._save_quantity_changes(self.shared, self.access, [{'index': 0, 'quantity': quantity}])
            main = tiktok.load_snapshot(self.shared)['sheets'][tiktok.MAIN_SHEET]
            self.assertEqual(expected, main['rows'][1][8])

    def test_read_only_and_unwritable_store_cannot_create(self):
        for access, items in [
            ({**self.access, 'can_write': False}, [{'index': 0, 'quantity': 100}]),
            (self.access, [{'index': 1, 'quantity': 100}]),
            (self.access, [{'index': 0, 'quantity': 100}, {'index': 1, 'quantity': 100}]),
        ]:
            with self.subTest(items=items), patch.object(tiktok, 'scoped_query_executor', return_value=(None, access)):
                self.assertEqual(403, self.post(items).status_code)
        self.create.assert_not_called()
        self.audit_start.assert_not_called()
        self.assertEqual(self.original, self.shared.read_bytes())

    def test_rejects_invalid_duplicate_stale_and_ineligible_details(self):
        invalid = [[], [None], [{'index': -1, 'quantity': 100}], [{'index': 0.5, 'quantity': 100}],
                   [{'index': True, 'quantity': 100}], [{'index': 3, 'quantity': 100}],
                   [{'index': 0, 'quantity': 0}], [{'index': 0, 'quantity': 1.5}],
                   [{'index': 0, 'quantity': True}], [{'index': 0, 'quantity': 2147483648}],
                   [{'index': 2, 'quantity': 100}], [{'index': 0, 'quantity': 100, 'sku': 'STALE'}],
                   [{'index': 0, 'quantity': 100}, {'index': 0, 'quantity': 100}]]
        for items in invalid:
            with self.subTest(items=items):
                self.assertEqual(400, self.post(items).status_code)
        self.create.assert_not_called()
        self.assertEqual(self.original, self.shared.read_bytes())

    def test_missing_snapshot_and_module_permission_are_enforced(self):
        with patch.object(tiktok, '_resolve_snapshot_for_user', return_value=(None, False)):
            self.assertEqual(404, self.post().status_code)
        self.permission.return_value = (False, 'denied')
        self.assertEqual(403, self.post().status_code)
        self.create.assert_not_called()

    def test_audit_failure_blocks_sellfox_call(self):
        self.audit_start.side_effect = RuntimeError('audit unavailable')
        self.assertEqual(503, self.post().status_code)
        self.create.assert_not_called()

    def test_service_rejection_and_uncertain_result_are_returned(self):
        for error, status in [(tiktok.sellfox_purchase.PurchaseRejected('拒绝'), 400),
                              (tiktok.sellfox_purchase.PurchaseUncertain('请核对'), 409)]:
            with self.subTest(status=status):
                self.create.side_effect = error
                response = self.post()
                self.assertEqual(status, response.status_code)
                self.assertEqual(str(error), response.get_json()['message'])
                if status == 409:
                    self.assertTrue(response.get_json()['uncertain'])

    def test_repeated_request_uses_durable_ledger_without_duplicate_send(self):
        sender = Mock(return_value={'planNo': 'TEST'})
        self.create.side_effect = lambda payload, ledger: CREATE_ONCE(payload, ledger, sender=sender)
        first, second = self.post(), self.post()
        self.assertEqual(200, first.status_code)
        self.assertEqual(200, second.status_code)
        self.assertFalse(first.get_json()['reused'])
        self.assertTrue(second.get_json()['reused'])
        sender.assert_called_once()


if __name__ == '__main__':
    unittest.main()
