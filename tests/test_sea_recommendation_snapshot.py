import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from flask import Flask
from openpyxl import load_workbook

import daily_replenishment_operation as operation
from tests.test_daily_replenishment import build_sample_dataset


class SeaRecommendationSnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = Flask(__name__)
        self.app.config['DAILY_REPLENISHMENT_OPERATION_OUTPUT_DIR'] = temp.name
        context = self.app.app_context()
        context.push()
        self.addCleanup(context.pop)
        self.access = {'visible_skus': {'SKU-A'}, 'read_stores': {'1'}, 'can_write': True}
        self.path = Path(temp.name) / 'snapshot.xlsx'

    def save(self, recommendations=None):
        sheets = {} if recommendations is None else {
            operation.SEA_RECOMMENDATION_SHEET: {'columns': ['SKU', '日均销量'], 'rows': recommendations}
        }
        operation.save_operation_workbook({'main': build_sample_dataset(), 'sheets': sheets}, self.path)

    def get(self, query):
        with self.app.test_request_context(method='GET'), \
             patch.object(operation, '_current_user_name', return_value='test'), \
             patch.object(operation, 'scoped_query_executor', return_value=(query, self.access)), \
             patch.object(operation, '_resolve_snapshot_for_user', return_value=(self.path, True)):
            return operation.sea_shipping_recommendations.__wrapped__().get_json()

    def test_repeated_reads_use_snapshot_and_still_scope_skus(self):
        self.save([['SKU-A', 21.5], ['SKU-B', 40]])
        query = Mock(side_effect=AssertionError('recommendation reads must not query SQL'))
        for _ in range(2):
            result = self.get(query)
            self.assertEqual(result['items'], [{'sku': 'SKU-A', 'avg_daily_sales': 21.5}])
            self.assertTrue(result['snapshot_ready'])
        query.assert_not_called()
        scoped = operation._scope_snapshot_payload(operation.load_snapshot_cached(self.path), self.access)
        self.assertEqual(scoped['sheets'][operation.SEA_RECOMMENDATION_SHEET]['rows'], [['SKU-A', 21.5]])

    def test_old_snapshot_does_not_fall_back_to_database_and_migrates_once(self):
        self.save()
        query = Mock(return_value=[('SKU-A', 21.5)])
        self.assertFalse(self.get(query)['snapshot_ready'])
        query.assert_not_called()
        self.assertTrue(operation.populate_sea_recommendation_snapshot(self.path, query_executor=query))
        self.assertFalse(operation.populate_sea_recommendation_snapshot(self.path, query_executor=query))
        query.assert_called_once()
        self.assertEqual(self.get(query)['items'][0]['sku'], 'SKU-A')
        query.assert_called_once()

    def test_generation_queries_recommendations_once_and_persists_hidden_sheet(self):
        query = Mock(side_effect=lambda sql: [('SKU-A', 25)] if 'sea_shipping_recommendations' in sql else [])
        with patch.object(operation, '_settings', return_value={}), \
             patch.object(operation.base, 'generate_database_dataset', return_value=build_sample_dataset()), \
             patch.object(operation.base, 'generate_button_sheets', return_value={}):
            dataset = operation.generate_operation_dataset(query_executor=query)
        calls = [call for call in query.call_args_list if 'sea_shipping_recommendations' in call.args[0]]
        self.assertEqual(len(calls), 1)
        operation.save_operation_workbook(dataset, self.path)
        self.assertEqual(operation.load_snapshot(self.path)['sheets'][operation.SEA_RECOMMENDATION_SHEET]['rows'], [['SKU-A', 25]])
        book = load_workbook(self.path)
        self.addCleanup(book.close)
        self.assertEqual(book[operation.SEA_RECOMMENDATION_SHEET].sheet_state, 'hidden')

    def test_successful_add_removes_recommendation_from_persistent_snapshot(self):
        self.save([['SKU-A', 25], ['SKU-B', 40]])
        operation.load_snapshot_cached(self.path)
        query = Mock(return_value=[])
        with self.app.test_request_context(method='POST', json={'skus': ['SKU-A']}), \
             patch.object(operation, '_current_user_name', return_value='test'), \
             patch.object(operation, 'scoped_query_executor', return_value=(query, self.access)), \
             patch.object(operation, 'get_shared_today_snapshot', return_value=self.path), \
             patch.object(operation, 'get_today_snapshot', return_value=None), \
             patch.object(operation, 'dui_db') as write:
            result = operation.sea_shipping_recommendations.__wrapped__().get_json()
        self.assertTrue(result['success'])
        write.assert_called_once()
        self.assertEqual(operation.load_snapshot_cached(self.path)['sheets'][operation.SEA_RECOMMENDATION_SHEET]['rows'], [['SKU-B', 40]])

    def json_snapshot(self):
        path = self.path.with_suffix('.json')
        payload = {
            'sheets': {
                '日常补货': {'columns': ['SKU', '订货量'], 'rows': [['SKU-A', 150]]},
                operation.SEA_RECOMMENDATION_SHEET: {
                    'columns': ['SKU', '日均销量'], 'rows': [['SKU-A', 25], ['SKU-B', 40]],
                },
            },
            'generation': {'shared_revision': 'current'},
            'calculation_context': {'ocean': ['OLD'], 'history': {'SKU-A': [1, 2, 3]}},
            'low_margin_basis': [['SKU-A', .2]],
        }
        operation.save_json_snapshot(path, payload)
        return path, payload

    def test_json_sheet_update_preserves_snapshot_and_existing_readers_without_deepcopy(self):
        path, payload = self.json_snapshot()
        existing = operation.load_snapshot_cached(path, copy_payload=False)
        with patch.object(operation.copy, 'deepcopy', side_effect=AssertionError('full snapshot copy')):
            self.assertTrue(operation._write_snapshot_sheet(path, removed_skus={'SKU-A'}))
        current = operation.load_snapshot_cached(path, copy_payload=False)
        self.assertEqual(existing, payload)
        self.assertEqual(current['sheets'][operation.SEA_RECOMMENDATION_SHEET]['rows'], [['SKU-B', 40]])
        for key in ['generation', 'calculation_context', 'low_margin_basis']:
            self.assertEqual(current[key], payload[key])
        self.assertEqual(current['sheets']['日常补货'], payload['sheets']['日常补货'])
        with operation._snapshot_cache_lock:
            operation._snapshot_cache.pop(str(path.resolve()))
        self.assertEqual(operation.load_snapshot_cached(path), current)

    def test_cached_json_remains_isolated_from_mutable_callers(self):
        path, payload = self.json_snapshot()
        payload['sheets']['日常补货']['rows'][0][1] = 999
        self.assertTrue(operation._write_snapshot_sheet(path, removed_skus={'SKU-A'}))
        response = operation.load_snapshot_cached(path)
        response['sheets']['日常补货']['rows'][0][1] = 888
        cached = operation.load_snapshot_cached(path, copy_payload=False)
        self.assertEqual(cached['sheets']['日常补货']['rows'][0][1], 150)

    def test_json_noop_does_not_write_snapshot(self):
        path, _ = self.json_snapshot()
        with patch.object(operation, 'save_json_snapshot') as save:
            self.assertFalse(operation._write_snapshot_sheet(path, removed_skus={'NOT-PRESENT'}))
        save.assert_not_called()

    def test_replacement_rows_and_columns_are_not_shared_with_caller(self):
        path, _ = self.json_snapshot()
        rows, columns = [['SKU-A', 42]], ['SKU', '日均销量']
        operation._write_snapshot_sheet(path, rows=rows, columns=columns)
        rows[0][1] = 999
        columns[1] = 'changed'
        sheet = operation.load_snapshot_cached(path, copy_payload=False)['sheets'][operation.SEA_RECOMMENDATION_SHEET]
        self.assertEqual(sheet['rows'], [['SKU-A', 42]])
        self.assertEqual(sheet['columns'], ['SKU', '日均销量'])

    def test_failed_json_update_keeps_disk_and_cached_snapshot(self):
        path, payload = self.json_snapshot()
        before = path.read_bytes()
        with self.assertRaises(ValueError):
            operation._write_snapshot_sheet(path, rows=[['SKU-A', float('nan')]])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(operation.load_snapshot_cached(path), payload)


if __name__ == '__main__':
    unittest.main()
