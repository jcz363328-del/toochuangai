import copy
import tempfile
import unittest
from datetime import date, timedelta
from io import BytesIO
from unittest.mock import patch

from flask import Flask, session
from openpyxl import load_workbook

import daily_replenishment_operation as op
import smart_replenishment as smart
from tests.test_daily_replenishment import build_sample_dataset
from tests.test_smart_replenishment import empty_context, make_row


class SharedRefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Flask(__name__)
        self.app.secret_key = 'test'
        self.app.config['DAILY_REPLENISHMENT_OPERATION_OUTPUT_DIR'] = self.temp.name
        dataset = build_sample_dataset()
        dataset['rows'] = [make_row(store='1', available=60, daily=10),
                           make_row(store='2', sku='SKU-B', available=60, daily=10)]
        self.dataset = {'main': dataset, 'sheets': {
            '每日库存': {'columns': ['SKU', '数量'], 'rows': [['SKU-A', 60], ['SKU-B', 60]]},
            '低毛利率': {'columns': ['SKU', '近期销售额', '近期毛利', '毛利率', '筛选规则'], 'rows': []},
        }}
        op._refresh_jobs.clear()
        self.context = patch.object(smart, 'build_context', return_value=empty_context())
        self.context.start()
        self.addCleanup(self.context.stop)

    def access(self, store):
        return {'read_stores': {store}, 'write_stores': {store},
                'visible_skus': {'SKU-A' if store == '1' else 'SKU-B'}, 'can_write': True}

    def refresh(self, dataset=None, *, expected_status='completed'):
        with self.app.test_request_context('/'), \
             patch.object(op, '_current_user_name', return_value='同一显示名'), \
             patch.object(op, 'scoped_query_executor', return_value=(lambda sql: [], self.access('1'))), \
             patch.object(op.base, 'resolve_source_path', return_value=None), \
             patch.object(op.base, 'sf_db', return_value=[]), \
             patch.object(op, 'generate_operation_dataset', return_value=dataset or self.dataset) as generate, \
             patch.object(op._refresh_executor, 'submit', side_effect=lambda f: f()):
            session['feishu_user_id'] = 'account-A'
            response, status = op.refresh.__wrapped__()
            self.assertEqual(202, status)
            self.assertIs(generate.call_args.kwargs['query_executor'], op.base.sf_db)
            job_id = response.get_json()['jobId']
            self.assertEqual(expected_status, op._refresh_jobs[job_id]['status'], op._refresh_jobs[job_id])
            if expected_status != 'completed':
                return op._refresh_jobs[job_id]
            result = op.refresh_status.__wrapped__(job_id).get_json()
            self.assertEqual(['1'], [r[1] for r in result['sheets'][op.base.SHEET_NAME]['rows']])
            return result

    def read(self, owner, store='1', endpoint='data', **request_options):
        with self.app.test_request_context('/', **request_options), \
             patch.object(op, '_current_user_name', return_value='同一显示名'), \
             patch.object(op, 'scoped_query_executor', return_value=(lambda sql: [], self.access(store))), \
             patch.object(op.base, 'sf_db', side_effect=AssertionError('Personal reads must use frozen inputs')), \
             patch.object(smart, 'build_context', side_effect=AssertionError('Personal reads must not rebuild inputs')):
            session['feishu_user_id'] = owner
            return self.app.make_response(getattr(op, endpoint).__wrapped__())

    def test_one_refresh_updates_all_accounts_with_their_own_parameters_and_scope(self):
        with self.app.app_context():
            op._operation_parameters(owner='account-A', values=dict(op.OPERATION_PARAMETER_DEFAULTS, target_a=100))
            op._operation_parameters(owner='account-B', values=dict(op.OPERATION_PARAMETER_DEFAULTS, target_a=120))
        first = self.refresh()
        self.assertEqual(400, first['sheets'][op.base.SHEET_NAME]['rows'][0][13])
        self.assertEqual(first['snapshot']['client_cache_prefix'],
                         self.read('account-A').get_json()['snapshot']['client_cache_prefix'])
        # Clear process caches to verify that all inputs survive a service restart.
        with op._snapshot_cache_lock:
            op._snapshot_cache.clear()
        with patch.object(op, 'generate_operation_dataset', side_effect=AssertionError('Repeated generation')):
            second = self.read('account-B', '2').get_json()
            self.assertEqual(600, second['sheets'][op.base.SHEET_NAME]['rows'][0][13])
            self.assertEqual(['2'], [r[1] for r in second['sheets'][op.base.SHEET_NAME]['rows']])
            self.assertEqual([['SKU-B', 60]], second['sheets']['每日库存']['rows'])
            self.assertNotIn('calculation_context', second)
            self.assertNotIn('low_margin_basis', second)
            exported = self.read('account-B', '2', endpoint='download')
            exported.direct_passthrough = False
            book = load_workbook(BytesIO(exported.get_data()), read_only=True)
            self.assertEqual(600, list(book[op.base.SHEET_NAME].values)[1][13])
            book.close()
        with self.app.app_context():
            full = op.load_snapshot_cached(op.get_shared_today_snapshot())
            self.assertEqual(2, len(full['sheets'][op.base.SHEET_NAME]['rows']))
            self.assertIn('calculation_context', full)
            self.assertNotIn('operation_parameters', full['generation'])

    def test_new_shared_version_replaces_stale_personal_data_and_invalidates_lazy_reads(self):
        self.refresh()
        before = self.read('account-B').get_json()
        version = before['snapshot']['client_cache_key']
        updated = copy.deepcopy(self.dataset)
        updated['main']['rows'][0]['values'][4] = 987
        self.refresh(updated)
        stale = self.read('account-B', query_string={'sheet': '每日库存', 'version': version})
        self.assertEqual(409, stale.status_code)
        after = self.read('account-B').get_json()
        self.assertEqual(987, after['sheets'][op.base.SHEET_NAME]['rows'][0][4])
        self.assertNotEqual(before['generation']['shared_revision'], after['generation']['shared_revision'])
        self.assertNotEqual(version, after['snapshot']['client_cache_key'])

    def test_manual_quantity_survives_reads_and_does_not_change_other_accounts(self):
        self.refresh()
        response = self.read('account-B', endpoint='update_order_quantities', method='POST',
                             json={'changes': [{'index': 0, 'sku': 'SKU-A', 'quantity': 999}]})
        self.assertTrue(response.get_json()['success'])
        self.assertEqual(999, self.read('account-B').get_json()['sheets'][op.base.SHEET_NAME]['rows'][0][13])
        self.assertEqual(200, self.read('account-A').get_json()['sheets'][op.base.SHEET_NAME]['rows'][0][13])

    def create_plan(self, quantity, *, error=None, reused=False, sku="SKU-A"):
        with self.app.test_request_context('/'), \
                patch.object(op, 'scoped_query_executor', return_value=(None, self.access('1'))), \
                patch.object(op, '_purchase_plan_sku_map', return_value={"SKU-A": "BUY-A"}), \
                patch.object(op, '_purchase_plan_notes', return_value={}), \
                patch.object(op.purchase_audit, '_start'), patch.object(op.purchase_audit, '_write_result'), \
                patch.object(op.sellfox_purchase, 'create_once', side_effect=error,
                             return_value=({"planNo": "test"}, reused)) as remote:
            session['feishu_user_id'] = 'account-A'
            item = dict(index=0, sku=sku, store='1', quantity=quantity)
            response = self.app.make_response(op.create_confirmed_plan("运营甲", "account-A", {"items": [item]}))
            if sku != 'SKU-A':
                remote.assert_not_called()
            else:
                remote.assert_called_once()
            return response

    def test_success_publishes_by_original_sku_across_scopes_and_survives_rebuild(self):
        first = self.dataset['main']['rows'][0]
        first['values'][0] = '运营甲'
        second = make_row(store='2', sku='SKU-A', total=200, pending=50, daily=5)
        second['values'][0] = '运营乙'
        self.dataset['main']['rows'].extend([second, make_row(store='2', sku='BUY-A')])
        self.refresh()
        self.read('account-B', '2', endpoint='update_order_quantities', method='POST',
                  json={'changes':[dict(index=0, sku='SKU-B', quantity=777)]})
        before = self.read('account-B', '2').get_json()
        version = before['snapshot']['client_cache_key']
        original = before['sheets'][op.base.SHEET_NAME]['rows']
        response = self.create_plan(350)
        self.assertTrue(response.get_json()['success'], response.get_json())
        self.assertFalse(response.get_json()['snapshot_warning'])
        with self.app.app_context():
            shared = op.load_snapshot(op.get_shared_today_snapshot())
            rows = shared['sheets'][op.base.SHEET_NAME]['rows']
            self.assertEqual([350, 46], rows[0][13:15])
            self.assertEqual([350, 120], rows[2][13:15])
            existing = op.load_snapshot(op._parameter_snapshot_path('account-B'))
            self.assertEqual([350, 120], existing['sheets'][op.base.SHEET_NAME]['rows'][1][13:15])
            with op._snapshot_cache_lock:
                op._snapshot_cache.clear()
        self.assertEqual(409, self.read('account-B', '2', query_string={'version': version}).status_code)
        visible = self.read('account-B', '2').get_json()['sheets'][op.base.SHEET_NAME]['rows']
        self.assertEqual(['2', '2', '2'], [row[1] for row in visible])
        self.assertEqual(original[0], visible[0])
        self.assertEqual(777, visible[0][13])
        self.assertEqual(original[2], visible[2])  # same mapped purchase SKU, different original SKU
        self.assertEqual([350, 120], visible[1][13:15])
        self.assertEqual(original[1][:13], visible[1][:13])
        self.assertEqual([350, 46], self.read('account-A').get_json()['sheets'][op.base.SHEET_NAME]['rows'][0][13:15])
        self.assertEqual(350, self.read('new-account', '2').get_json()['sheets'][op.base.SHEET_NAME]['rows'][1][13])
        self.read('account-B', '2', endpoint='operation_parameters', method='PUT',
                  json=dict(op.OPERATION_PARAMETER_DEFAULTS, target_a=115))
        self.assertEqual(350, self.read('account-B', '2').get_json()['sheets'][op.base.SHEET_NAME]['rows'][1][13])
        self.dataset['main']['rows'][0]['values'][4] = 200
        self.assertEqual([350, 56], self.refresh()['sheets'][op.base.SHEET_NAME]['rows'][0][13:15])

    def test_failed_or_replayed_confirmation_never_overwrites_another_plan(self):
        self.refresh()
        before = self.read('account-B').get_json()
        for exc, status in ((op.sellfox_purchase.PurchaseRejected("拒绝"), 400),
                            (op.sellfox_purchase.PurchaseUncertain("超时"), 409)):
            self.assertEqual(status, self.create_plan(222, error=exc).status_code)
        self.assertEqual(400, self.create_plan(222, sku="SKU-B").status_code)
        self.assertEqual(before["sheets"], self.read('account-B').get_json()["sheets"])
        self.assertEqual(200, self.read('account-A').get_json()["sheets"][op.base.SHEET_NAME]["rows"][0][13])
        self.assertEqual(0, self.read('account-B', endpoint='sellfox_quantity_version').get_json()['version'])
        self.create_plan(220)
        self.create_plan(430)
        self.create_plan(220, reused=True)
        self.assertEqual(430, self.read('account-B').get_json()['sheets'][op.base.SHEET_NAME]['rows'][0][13])
        self.assertEqual(2, self.read('account-B', endpoint='sellfox_quantity_version').get_json()['version'])

    def test_delayed_snapshot_write_recovers_without_recreating_plan(self):
        self.refresh()
        with patch.object(op, '_write_order_quantities', side_effect=OSError('file busy')):
            result = self.create_plan(350).get_json()
        self.assertTrue(result['success'])
        self.assertIn("勿重复创建", result["snapshot_warning"])
        self.assertEqual(350, self.read("account-A").get_json()['sheets'][op.base.SHEET_NAME]['rows'][0][13])
        self.assertEqual(350, self.read("account-B").get_json()['sheets'][op.base.SHEET_NAME]['rows'][0][13])

    def test_duplicate_source_sku_in_one_receipt_is_totalled_only_for_that_day(self):
        self.refresh()
        with self.app.app_context():
            path = op._parameter_snapshot_path("account-A")
            original = op.load_snapshot(path)
            op._publish_sellfox_quantities(date.today().isoformat(), ["SKU-A", "SKU-A"],
                                            [[None]*8+[150], [None]*8+[200]], path, False, "运营甲")
            self.assertEqual(350, op.load_snapshot(path)["sheets"][op.base.SHEET_NAME]["rows"][0][13])
            with patch.object(op, "date") as calendar:
                calendar.today.return_value = date.today() + timedelta(days=1)
                tomorrow, changes = op._apply_synced_quantities(original, recalculated=True)
                self.assertEqual({}, changes)
                self.assertEqual(200, tomorrow["sheets"][op.base.SHEET_NAME]["rows"][0][13])

    def test_scope_changes_rebuild_private_result_instead_of_reusing_restricted_rows(self):
        self.refresh()
        first = self.read('account-B', '1').get_json()
        second = self.read('account-B', '2').get_json()
        self.assertEqual(['1'], [r[1] for r in first['sheets'][op.base.SHEET_NAME]['rows']])
        self.assertEqual(['2'], [r[1] for r in second['sheets'][op.base.SHEET_NAME]['rows']])

    def test_initial_cache_rechecks_scope_owner_revision_and_synced_quantities(self):
        self.refresh()
        initial = {'view': 'initial'}
        response = self.read('account-B', query_string=initial)
        headers = {'If-None-Match': response.headers['ETag']}
        self.assertEqual((response.get_json()['snapshot']['client_cache_key'], True), response.get_etag())
        with patch.object(op, '_scope_snapshot_payload', side_effect=AssertionError('No row copy on a hit')):
            hit = self.read('account-B', query_string=initial, headers=headers)
            self.assertEqual(304, hit.status_code)
            self.assertEqual(b'', hit.get_data())
            self.assertTrue(hit.cache_control.no_store)
        self.assertEqual(200, self.read('account-A', query_string=initial, headers=headers).status_code)
        self.assertEqual(200, self.read('account-B', query_string={'sheet': '每日库存'}, headers=headers).status_code)
        changed = self.read('account-B', '2', query_string=initial, headers=headers)
        self.assertEqual(['2'], [r[1] for r in changed.get_json()['sheets'][op.base.SHEET_NAME]['rows']])
        self.refresh()
        refreshed = self.read('account-B', '2', query_string=initial, headers={'If-None-Match': changed.headers['ETag']})
        self.assertEqual(200, refreshed.status_code)
        with self.app.app_context(), op._parameter_db() as db:
            db.execute("INSERT INTO sellfox_quantities(day,sku,quantity) VALUES (?,?,?)",
                       (date.today().isoformat(), 'SKU-B', 851))
        synced = self.read('account-B', '2', query_string=initial, headers={'If-None-Match': refreshed.headers['ETag']})
        self.assertEqual(851, synced.get_json()['sheets'][op.base.SHEET_NAME]['rows'][0][13])

    def test_personal_recalculation_never_edits_shared_cached_rows_or_comments(self):
        self.refresh()
        with self.app.app_context():
            shared = op.load_snapshot_cached(op.get_shared_today_snapshot(), copy_payload=False)
            before = copy.deepcopy(shared)
            op._operation_parameters(owner='account-B', values=dict(op.OPERATION_PARAMETER_DEFAULTS, target_a=120))
        personal = self.read('account-B').get_json()
        self.assertEqual(600, personal['sheets'][op.base.SHEET_NAME]['rows'][0][13])
        self.assertEqual(before, shared)

    def test_parameter_save_reuses_shared_inputs_without_changing_other_accounts(self):
        self.refresh()
        before = self.read('account-A').get_json()
        with self.app.app_context():
            shared = op.get_shared_today_snapshot()
            original = shared.read_bytes()
        values = dict(op.OPERATION_PARAMETER_DEFAULTS, target_a=120)
        saved = self.read('account-B', endpoint='operation_parameters', method='PUT', json=values).get_json()
        self.assertTrue(saved['recalculated'])
        self.assertEqual(600, saved['quantity_updates'][0]['quantity'])
        self.assertEqual(original, shared.read_bytes())
        self.assertEqual(before['sheets'], self.read('account-A').get_json()['sheets'])

    def test_failed_refresh_keeps_previous_shared_version(self):
        self.refresh()
        before = self.read('account-B').get_json()
        with patch.object(op, '_shared_calculation_inputs', side_effect=RuntimeError('Unavailable inputs')):
            job = self.refresh(expected_status='failed')
            self.assertEqual('Unavailable inputs', job['message'])
        self.assertEqual(before['generation'], self.read('account-B').get_json()['generation'])

    def test_low_margin_settings_filter_the_same_shared_basis_for_each_account(self):
        with self.app.app_context():
            today = op._settings()['as_of_date']
            rows = [['SKU-A', today.isoformat(), 100, 15, 100, (today - timedelta(days=200)).isoformat()],
                    ['SKU-B', today.isoformat(), 100, 1, 100, (today - timedelta(days=200)).isoformat()]]
            payload = op._sheet_payload(self.dataset)
            payload.update(low_margin_basis=rows, calculation_context={'history': {}, 'ocean': [], 'clearance': []})
            payload['generation']['shared_revision'] = 'basis-test'
            op.save_json_snapshot(op.get_shared_snapshot_path(), payload)
            op._operation_parameters(owner='account-B', values=dict(op.OPERATION_PARAMETER_DEFAULTS, low_margin_threshold=0.2))
        self.assertEqual([], self.read('account-A').get_json()['sheets']['低毛利率']['rows'])
        rows = self.read('account-B').get_json()['sheets']['低毛利率']['rows']
        self.assertEqual(['SKU-A'], [row[0] for row in rows])

    def test_decoded_inputs_are_private_and_preserve_sales_history(self):
        encoded = {'history': {'SKU-A': [['2026-12-01', 10], ['2026-12-02', 20]]},
                   'stock': {'SKU-A': {'available': 60}}, 'ocean': ['SKU-A'], 'clearance': []}
        original = copy.deepcopy(encoded)
        first = op._decode_calculation_context(encoded)
        self.assertEqual([(date(2026, 12, 1), 10), (date(2026, 12, 2), 20)], first['history']['SKU-A'])
        first['history']['SKU-A'].append((date(2026, 12, 3), 999))
        first['stock']['SKU-A']['available'] = 0
        first['ocean'].clear()
        self.assertEqual(original, encoded)
        second = op._decode_calculation_context(encoded)
        self.assertEqual(2, len(second['history']['SKU-A']))
        self.assertEqual(60, second['stock']['SKU-A']['available'])
        self.assertEqual({'SKU-A'}, second['ocean'])

    def test_low_margin_date_boundaries_and_inaccessible_rows(self):
        settings = dict(op.OPERATION_PARAMETER_DEFAULTS, as_of_date=date(2026, 12, 4),
                        low_margin_recent_days=30, low_margin_listing_days=60, low_margin_threshold=0.1)
        basis = [['SKU-A', '2026-11-04', 100, 5, 100, '2026-10-05'],
                 ['SKU-A', '2026-12-04', 100, 5, 100, '2026-10-05'],
                 ['SKU-A', '2026-11-03', 999, 0, 999, '2026-10-05'],
                 ['SKU-A', '2026-12-04', 999, 0, 999, '2026-10-06'],
                 ['SKU-A', None, 999, 0, 999, '2026-10-05'],
                 ['SKU-A', '2026-12-04', 999, 0, 999, None],
                 ['SKU-B', '2026-12-04', 999, 0, 999, '2026-10-05']]
        original = copy.deepcopy(basis)
        rows = op._personal_low_margin_rows(basis, settings, self.access('1'))
        self.assertEqual(1, len(rows))
        self.assertEqual(['SKU-A', 200, 10], rows[0][:3])
        self.assertAlmostEqual(10 / 200.0001, rows[0][3])
        self.assertEqual(original, basis)

    def test_personal_snapshot_is_never_used_as_a_full_shared_snapshot(self):
        with self.app.app_context():
            own = op.get_snapshot_path(user_name='高冉')
            own.parent.mkdir(parents=True, exist_ok=True)
            own.write_bytes(b'large but scoped snapshot' * 100)
            self.assertIsNone(op.get_shared_today_snapshot())
